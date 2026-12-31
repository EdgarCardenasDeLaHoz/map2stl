# Mesh pipeline

How a DEM plus vector layers becomes one printable solid: the two-stage pipeline, the city model's scale rules, export formats, build speed and caches. Related: [architecture.md](architecture.md), [terrain-dem.md](terrain-dem.md).

### 2026-12-31 — Export does not cache the terrain stage; the terrain solid is warmed after a preview
- **Decision:** F-PREVIEWREUSE step 3 (cache `terrain_stage` by array digest) is dropped. Step 4 goes ahead: after a plain preview, the full terrain solid is built in a single-slot background task so the export finds it in `city_terrain`.
- **Why:** `scripts/perf/export_reuse_timing.py`, offline, test-mode DEM, STL, median of 3:

  | Grid | Run | terrain_stage | terrain_solid | export wall | stage share |
  |---|---|---|---|---|---|
  | 600 (default) | cold | 0.049 s | 0.319 s | 0.810 s | 6.0 % |
  | 600 | warm | 0.037 s | 0.013 s (hit) | 0.151 s | 24.4 % |
  | 1000 | cold | 0.118 s | 0.839 s | 2.153 s | 5.5 % |
  | 1000 | warm | 0.099 s | 0.028 s (hit) | 0.298 s | 33.2 % |

  The bar was 0.5 s or 10 % on a typical region. A first export spends 5–6 % (about 0.1 s) in the stage the preview already ran, so caching it saves too little for a 9 MB cache entry per region. The terrain solid is 39 % of a first export at grid 1000; building it while the user looks at the preview takes that off the export. Grid size, not the elevation values, drives both costs, so the test-mode DEM stands in for a real region.
- **Rejected:** caching the terrain stage (step 3).
- **Supersedes / superseded by:** —
- **Source:** F-PREVIEWREUSE step 2; the user pre-approved step 4 on 2026-12-31.

### 2026-12-23 — The city raster request names the city task, not the geometry
- **Decision:** `POST /api/cities/raster` takes `city_task_id` (`app/server/schemas.py::CityRasterRequest`); the server reads buildings/roads/waterways from `app/server/core/city/city_fetch_tasks.py::get_task(id).result` (`app/server/routers/cities.py::_task_raster_inputs`, which merges tower/church/fortification polygons into the buildings as `city-overlay.js::loadCityData` does). The client sends `appState.osmCityTaskId` (set when the fetch lands, cleared with the overlay) and retries once with the full features if the call fails (task expired: 409). The raster cache key now includes a digest of the features rasterised (`_features_digest`: geometry, `height_m`, `road_width_m`; memoised on the task).
- **Why:** measured on Granada Alhambra: the body was 19.4 MB (24,005 buildings); parsing it on the event loop while city jobs held the GIL made the call take 6-21 s live. Cold route 4.1 s -> 3.5 s with no parse (0.58 s) and cached 0.16 s -> 0.08 s. The old key held bbox, dim and scales only, so edited heights or a new fetch for the same bbox served a stale raster.
- **Rejected:** a digest of the whole JSON — 0.15 s with orjson over just the fields the rasteriser reads, and ignores irrelevant properties; keeping tasks longer than the registry's 300 s TTL — the full-features retry covers it.
- **Supersedes / superseded by:** —
- **Source:** `tests/test_server/test_city_raster_task.py`

### 2026-12-12 — Tree crowns are split per tree and shaped as domes, not one flat-topped blob per stand
- **Decision:** `city2stl/canopy.py::canopy_heights` (CANOPY_VERSION 3) splits the canopy mask into crowns with a marker watershed (`crown_labels`: markers = maxima of the nDSM smoothed with `min(sigma_mm, sep/3)`, at least `sep = max(crown_sep_min_m 3 m, crown_sep_mm 0.8 mm at print scale)` apart). Each crown gets one top, the highest cell of the 3x3-median nDSM (clip 30 m, floor 2.5 m now on the top only), and a paraboloid dome `top * (edge_frac + (1 - edge_frac) * (1 - (1 - d/R)^2))`, `edge_frac` 0.25, `d` the distance to the crown's own outline. Touching crowns meet in a valley at 25 % of their tops; no gap is cut, so a stand stays one printable solid. Final height (`app/server/core/export/terrain_height.py::_canopy_mm`, CACHE_VERSION 3) samples the canopy bilinearly instead of nearest. The vertical scale is unchanged: trees share `z_mm_per_m` with buildings.
- **Why:** user, 2026-12-12: trees in Final height and the model were blocky columns, the wrong height, and merged into blobs. Measured on a cached Granada REDIAM layer (1330 x 1741 cells at 1 m, 0.361 mm/m): of 6,218 nDSM crown peaks (7 m window), 69 % sat in a mask component shared with other peaks, one component held 503; after: 7,626 crowns, 1 crown holds 2 peaks. Crown top / raw nDSM crown max: 0.85 -> 0.90 (the mask-normalised blur pulled tops down; the remaining 10 % is the median's spike guard on 1 m cones). Outer wall: 64 % of the crown top (median 5.1 m) -> 25 % (2.5 m). Between neighbours: 61 % -> 25 % of the top. Heightfield TIN vertices at true scale +23 % (353,944 -> 436,823); at 2x exaggeration -4 %. Crowns 3.8 s for the 2.3 M-cell grid.
- **Rejected:** cutting a gap between crowns (one solid per tree): thousands of solids, each under the 1 mm2 drop threshold at small scales; a hemisphere profile: vertical tangent at the edge, so the wall stayed at ~50 % of the top on 1 m cells; p95 of the crown as its top: a cone's p95 is 78 % of its apex; scaling trees separately from buildings: they would stop matching each other.
- **Supersedes / superseded by:** the "Heights" paragraph of the 2026-10-17 Granada study (0.4 mm mask-normalised gaussian, floor 2.5 m on every cell).
- **Source:** `tests/test_city2stl/test_canopy.py::TestHeights`

### 2026-12-11 — A cut keeps the region's scale (same mm per metre), it is not refitted to Max size
- **Decision:** a cut (F-CUT) crops the region's grid to the rectangle and keeps the pixel pitch, so the print is exactly that piece of the whole-region print: same mm per metre horizontally, and the same vertical scale ("auto" z mode is decided on the whole region's diagonal; "fit" maps the whole region's relief, `ExportContext.region_relief_m`). `core/export/cut.py::cut_size` corrects `mm_per_pixel` by the ratio of the region's and the cut's `GeoGrid.m_per_px` (the cos(lat) drift between bbox centres), so terrain and city share one rule and mm per metre matches within 0.5 %. City builds read OSM from a cache entry covering the cut, else the region's entry clipped to the cut, never a new fetch.
- **Why:** user, 2026-12-11, chose "keep the region's scale" from the options in the F-CUT plan: a cut should be a piece of the region print, so two cuts of one region print at one scale and fit together.
- **Rejected:** refit the cut to the Max size setting - each cut would print at its own scale and a small cut would blow up to the same size as the whole region.
- **Supersedes / superseded by:** -
- **Source:** [F-CUT plan](../plans/active/F-CUT-region-cuts.md), `tests/test_geo2stl/test_cut.py`

### 2026-12-06 — A built-up layer from OSM landuse raises the settled area as a plateau under the buildings
- **Decision:** new city layer `builtup`: OSM `landuse=residential|commercial|retail|industrial` polygons (`city2stl/fetch.py::_layer_jobs`, cached per layer like `green`; not `construction`), `LayerStyle("raised", enabled=False, offset_mm=0.5)` in `city_model.py::DEFAULT_LAYERS`. `LAYER_PRIORITY` puts it after `green`: buildings, walls, water, rivers, roads, rail, trails and parks win where they overlap it, and the buildings extrude on top unchanged. It is on by itself when the model is finer than 1:5000 (`roof_shapes.py::builtup_for_scale`, the `ROOF_MIN_MM_PER_M` threshold) and the request does not set `layers.builtup.enabled` either way; `run_city_model` turns it on before the OSM layers are read, and drops it again (with a log line) if only that auto fetch fails. report.json `builtup` has `enabled`, `auto`, `features`. Extrude > Layers has a "Built-up area" row: Auto / Raised / Off and the amount in mm (the request omits `enabled` while Auto, `data-auto` on `#cityLayer_builtup_enabled`); presets save it as `builtup_layer`; the viewer legend lists it as "Built-up".
- **Why:** user asked "is the buildings layer missing buildings?" and "can we achieve something comparable using just the landuse layer for building coverage at this scale"; at Breckenridge's 1:14,865 a house prints 0.7 mm wide, so a filled area reads as the town where per-building solids cannot. Chose to build both this and the [print-size building floor](#2026-12-06--the-coarse-tier-keeps-buildings-at-least-1-mm-wide-on-the-print-large-only-is-the-switch-back) to compare ("Both, I'll compare"); with Small buildings on Large only, this is the hybrid (area fill plus the big buildings).
- **Rejected:** a `landuse=construction` fill (not settled land); a separate `LayerStyle` mode for plateaus (raised is the same solid as `green`); sitting it below roads in height (roads are 0.4 mm and the plateau 0.5, so a road is cut 0.1 mm into the plateau; if that grooves visibly, raise the road's amount or lower the plateau's).
- **Supersedes / superseded by:** -
- **Source:** `tests/test_server/test_builtup_layer.py`, `tests/js/layerLegend.test.js`

### 2026-12-06 — The coarse tier keeps buildings at least 1 mm wide on the print (Large only is the switch back)
- **Decision:** with `detail="coarse"` (regions over 10 km across) the smallest building is `roof_shapes.py::coarse_min_area(mm_per_m, coarse_buildings)`: `(1 mm / mm_per_m)^2` m², rounded down to 10 m², clamped to 5 m² .. `COARSE_MIN_BUILDING_AREA_M2` (1200). No scale known, or `coarse_buildings: "large"`: 1200 as before. Requests carry `mm_per_m` (the client computes it from the DEM, `mm/px` and bbox: `city-fetch.js::modelMmPerM`) and `coarse_buildings: "print" | "large"` (default print); `run_city_model` overrides `mm_per_m` with the model's own before `city_osm_params`. Extrude > Layers > Buildings has "Small buildings: By print size / Large only" (`#cityCoarseBuildings`); changing it reloads the city data and rebuilds. Breckenridge (1:14,865, 0.0673 mm/m): 1200 -> 220 m². report.json `coarse_buildings` records `min_area_m2`.
- **Why:** user asked "is the buildings layer missing buildings?" (Breckenridge kept 78 buildings of the thousands in the box) and, to compare remedies, "can we achieve something comparable using just the landuse layer for building coverage at this scale". Both were built, "Both, I'll compare": this entry (more buildings) and the [Built-up layer](#2026-12-06--a-built-up-layer-from-osm-landuse-raises-the-settled-area-as-a-plateau-under-the-buildings) (area fill; with Large only it is the hybrid). 1 mm is the narrowest footprint that prints as more than a speck (two 0.4 mm lines).
- **Rejected:** a fixed lower floor (e.g. 300 m²) - right at one scale only; no rounding - every Max size drag writes a cache entry. The OSM cache needed no change: an entry fetched at 220 m² serves a 1200 m² request by derivation, and a 220 request is served from the raw (0 m²) entry, never from a 1200 one (`_candidates` takes only entries at or below the request's min_area).
- **Supersedes / superseded by:** refines the fixed coarse floor in [config.py](../../app/server/config.py) (`COARSE_MIN_BUILDING_AREA_M2`), kept as the ceiling.
- **Source:** `tests/test_server/test_coarse_min_area.py`, `tests/js/cityFetch.test.js`

### 2026-12-06 — The Trails Display switches choose which trail features the city model builds
- **Decision:** `layers.trails.kinds = {ski, hiking, areas}` (default all true) in the city request, read by `export-handlers.js::_cityExtra` from `#trailsShowSki`, `#trailsShowHiking`, `#trailsShowAreas`. `app/server/core/export/city_model_task.py::run_city_model` filters the fetched trail features with `city2stl/citymodel/layers.py::filter_trail_kinds` before the build: Ski off drops ski features, Hiking off drops the rest, Area fill off drops Polygon/MultiPolygon features (ski runs mapped as lines stay, 30 m wide). `trail_kind(props)` is "ski" for any `piste:*` tag, `route=piste|ski` or `landuse=winter_sports`. Ski off stops `wants_ski_trails` from switching trails on. Toggling a switch rebuilds the Extrude model (`model-viewer.js` listener, as for `#cityTrees`).
- **Why:** User: "how do I turn off the ski areas as a region to subtract". The boxes only repainted the map overlay. Filtering before the build changes the feature digest, so the polygon and solid cache keys change with no extra key field.
- **Rejected:** a `LayerStyle` field (it would reach the cache key by hand and mix a feature filter with style); reusing the overlay's per-category fetch split (a feature's category there is the Overpass query it came from, not its tags).
- **Supersedes / superseded by:** -
- **Source:** `tests/test_city2stl/test_trail_kinds.py`

### 2026-12-05 — Roof shapes are skipped when a house prints under 2 mm
- **Decision:** a city model finer than 1:5000 (`ROOF_MIN_MM_PER_M = 0.2` horizontal mm per ground metre) builds with `roof_shapes` "off" even when the request says "auto"; report.json's `roof_shapes.reason` says why. An explicit "off" is unchanged. `app/server/core/city/roof_shapes.py::roof_shapes_for_scale`, called from `app/server/core/export/city_model_task.py::run_city_model`.
- **Why:** at Breckenridge's 1:14,900 a 10 m house prints 0.7 mm wide, under two nozzle widths, so a gable or hip cannot print, yet the classifier still ran on every build. User: "i thnk buildings are too small here for roof models". At 1:5000 the same house is 2 mm, five 0.4 mm lines.
- **Rejected:** a per-building size test (skip only small footprints) — downtown landmarks would still be classified, but the cost and the visible effect are both dominated by the many small houses, and a per-scale switch is one number the user can reason about.
- **Supersedes / superseded by:** —

### 2026-12-06 — Trees are cleared near walls and fortifications
- **Decision:** `city2stl/citymodel/build.py::_wall_keepout` buffers the printed footprints of the enabled `TREE_CLEAR_LAYERS` (walls, fortifications, towers; walls already widened to the print minimum) by `city2stl/canopy.py::wall_clearance_mm` = max(`WALL_CLEARANCE_M` 4 m, `WALL_CLEARANCE_MIN_MM` 1 mm at the print scale). `canopy.py::canopy_solids(clear=...)` subtracts it from the canopy outlines in 2D before triangulation, so preview and print (one code path) both drop it. The area removed is reported as `report["layers"]["trees"]["cleared_near_walls_m2"]`; the keep-out is part of the solids cache key.
- **Why:** user chose "Clear near walls" after Granada's Alhambra walls (OSM default 8 m, about 2.9 mm at 1:2,766) disappeared under lidar canopy that stands taller than them.
- **Rejected:** capping crown height near walls - leaves crowns hiding the wall top and distorts trees; leaving it to the user's Trees switch - loses all trees to keep walls.
- **Supersedes / superseded by:** —
- **Source:** `tests/test_city2stl/test_canopy.py::TestWallClearance`

### 2026-12-05 — The canopy mask is a 1 mm majority vote, not a 0.8 mm opening
- **Decision:** `city2stl/canopy.py::canopy_mask` runs `majority_filter` (binary median over a disk, `CanopyParams.majority_mm` 1.0 mm, `majority_frac` 0.5; cells past the array edge do not vote) on the raw mask, re-applies the building buffer, then opens with `open_mm` 0.4 mm (was 0.8). `CANOPY_VERSION` 2, so cached layers and solids rebuild. The ExG threshold (0.115) and the 2.5 m height floor are unchanged.
- **Why:** user, Breckenridge: "the tree cover layer ... seems to need a median filter, it also seems to be missing tree cover shown in the satellite". Measured on the cached Breckenridge inputs (USGS 3DEP nDSM at 2.17 m, z17 satellite, 0.0726 mm/m) against cached ESA WorldCover (tree 53.9 % of the box): nDSM > 2.5 m 41.8 % of cells, ExG > 0.115 59.2 %, OSM green 41.7 %, raw mask 38.5 %, final mask 22.4 %. Inside ESA tree: tall 69.5 %, raw 66.6 %, final 40.8 %, so the 0.8 mm (11 m) opening threw away 43 % of the raw canopy: lidar conifer crowns are narrow with ground between them on a 2 m grid, and the opening erased open stands while leaving 6,260 fragments. After: mask 40.3 %, ESA recall 72.4 %, share of the mask inside ESA tree 0.968 (was 0.982), 2,341 fragments. Granada (REDIAM 1 m, same scale): 17.6 ha -> 56.4 ha of the 81.5 ha raw, no growth over the town's roofs (images in session scratch `canopyfix/`).
- **Rejected:** a darker-conifer ExG rule - dark pixels already pass (tall ESA-tree cells with brightness < 40 pass ExG 99 %); the misses are bright gaps between crowns. The veg test drops only 4.2 % of tall ESA-tree cells. `majority_frac` 0.4 (recall 78 %, precision 0.954) and min height 2.0 m (+1.4 points) - small gains for more false canopy. The remaining ESA-tree misses are cells lidar reads below 2.5 m (gaps, regrowth). Known false positive left as is: a meadow strip west of Peak 7-8 that the lidar still reads as 12 m forest (older survey than the image) inside an OSM landuse=forest polygon.
- **Supersedes / superseded by:** refines the mask of [the canopy layer entry](#2026-10-17--the-lidar-tree-canopy-is-an-opt-in-trees-layer-built-only-where-a-vegetation-survey-covers-the-box).
- **Source:** `tests/test_city2stl/test_canopy_filter.py`

### 2026-12-05 — Finished canopy layers and negative roof answers are cached on disk
- **Decision:** `city2stl/canopy.py::canopy_layer` stores its layer in cache namespace `city_canopy`, keyed (`_layer_key`) by `MODEL_CACHE_VERSION`, `CANOPY_VERSION`, bbox, mm per metre, preview flag, providers, the `CanopyParams`, digests of the OSM buildings and green, and `CanopyFetch.fingerprint` (default `_default_fingerprint`: path, mtime and size of the survey nDSM cache entries plus the ExG image zoom and tile range). A hit skips the lidar load, the photo load, ExG and the mask. Only complete layers (survey plus satellite ExG) are stored; custom loaders without a fingerprint are never cached; `MAP2STL_CITY_CACHE=0` bypasses it. `app/server/core/city/roof_shapes.py::_classify_buildings` now stores a negative row (`source = "skipped"`, empty shape) for each building the classifier skipped, only when it answered at least one building of that batch, and loads the roof checkpoint only when a building is unanswered.
- **Why:** a profiled Breckenridge rebuild spent 19-27 s rebuilding the same canopy mask and about 10 s reclassifying 7 roofs, because the trees solid's key needs `canopy.digest()` and skipped roofs were never stored. Measured: `canopy_layer` 10.0 s cold (nDSM and tiles already cached), 0.19 s warm. `roof_model.load` already memoises per process (`_cache`); the cost was the first load after each restart.
- **Rejected:** keying on the loaded rasters - needs the load that is being skipped; hashing the satellite tile folder - thousands of files, the tile range and zoom stand in for it (re-downloaded imagery is not noticed until the survey entry changes or the version is bumped); storing negatives after an outage - could mark a city's roofs unclassifiable. Amended the same day: a batch where the model declined every building (Breckenridge: 7 of 7, every tile cached) stored nothing under the "at least one answered" rule and re-ran each build, so a decline is also final when the building's own tiles are all on disk (`city2stl/roof_tiles.py::ring_tiles_settled`, used by `app/server/core/city/roof_shapes.py::_tiles_settled`).
- **Supersedes / superseded by:** -
- **Source:** `tests/test_city2stl/test_canopy_cache.py`, `tests/test_city2stl/test_roof_negative_cache.py`

### 2026-12-05 — The Print view defaults to a lightning-infill, open-back map profile
- **Decision:** `slicer.py::PRINT_PROFILES` offers `map_open` (default) and `standard`. `map_open`: lightning infill 12% (support angle 45), 0 bottom layers, 3 top layers, no support, 0.3 mm adaptive layers with a 0.2 mm first layer, outer wall 50 mm/s, first layer 20 mm/s, 4-line brim, 220/60 C. The Print view picks the profile (remembered in localStorage); `POST /api/print/slice` takes `profile`.
- **Why:** the user's Cura 4.8 "Maps_fast" profile existed for speed and an open, reachable back (0 bottom layers), with gradual grid infill. Lightning infill only grows under the top surface, which is all a terrain model's inside does. Measured with CuraEngine 5.12.1 on the V3 SE profile: Philadelphia 1_4 4.2 h / 22.0 m (Maps_fast 9.7 h / 27.8 m), WestAmerica 1_4 4.7 h / 27.9 m (10.9 h / 41.2 m), Breckenridge r1c2 8.3 h / 39.4 m (Standard ~20 h / 97.8 m). User asked: "add the lightning profile to the print view".
- **Rejected:** infill every second layer (`infill_sparse_thickness` 0.6) - faster only on Philadelphia and used more filament on all three; Maps_fast as is - 2x slower in 5.12; support on - 0.4 m at most on these models. Risk not yet printed: top skin sagging between lightning branches on wide flat areas.
- **Supersedes / superseded by:** -
- **Source:** scratchpad lightning runs 2026-12-05; `tests/test_server/test_print_slice.py`

### 2026-12-05 — The Print view slices the Ender-3 V3 SE with settings resolved from Cura's own definitions
- **Decision:** the printer is the **Creality Ender-3 V3 SE** (M115 on COM8, 2026-12-05: Marlin, auto-levelling, direct drive), not the Ender-3 Pro. `app/server/core/export/cura_settings.py::resolve_settings` reads Cura's definition chain (`creality_ender3v3se` -> `creality_base` -> `fdmprinter`; extruder `creality_base_extruder_0` -> `fdmextruder`), the default quality (`base_global_standard` + `base_0.4_PLA_standard`, 0.2 mm) and `generic_pla_175`, then evaluates every `value` formula with a restricted `eval` (Cura helpers `extruderValue`, `extruderValues`, `resolveOrValue`, `defaultExtruderPosition`; a cycle or failing formula keeps the default and is listed in `Resolved.failed`). `slicer.py::engine_command` passes the result: settings that differ from what the engine reads out of the defs go to the global scope, per-extruder ones also to `-e0`; start/end gcode get `{tokens}` expanded, and the start gcode gets `G29` before `M420 S1` (`LEVEL_EVERY_PRINT`, `probe_before_printing`). The definitions are copied flat into a temp folder so the engine finds the extruder def (the "Couldn't find definition file creality_base_extruder_0" warning is gone). 728 settings resolved, 339 formulas, 0 failed; about 400 passed (the full list is ~50 kB, over Windows' 32 kB command-line limit).
- **Why:** the hand list diverged from the GUI (Ender-3 Pro speeds 50/25 mm/s against the V3 SE's 180/90, 20% infill, 0.4 mm lines). Measured: Breckenridge r1c2 20 h 04 min, 97.8 m / 292 g (hand list 22 h 59 min, 84.2 m / 251 g); 20 mm cube 24 min 22 s (hand list 18 min 11 s). The engine ignores a setting whose definition entry has a `value` key, so those are always sent.
- **Rejected:** a hand list per printer - drifts from Cura on every release; sending all ~700 settings - exceeds the command-line limit; Cura's 500 mm/s2 `machine_acceleration` - the firmware runs 2500, so `slicer.py::MACHINE_OVERRIDES` sets 2500 under every caller's overrides (user choice 2026-12-05: "2500, machine"); the 20 mm cube estimate drops from 24 min 22 s to 20 min 14 s, so it no longer matches the Cura GUI's estimate; Phoenix's tuned retraction, temperatures and wall speeds - user chose Cura stock.
- **Supersedes / superseded by:** supersedes [the explicit Ender-3 Pro settings table below](#2026-12-05--the-print-view-slices-with-curaengines-cli-and-an-explicit-ender-3-pro-settings-table-superseded); -
- **Source:** `tests/test_server/test_cura_settings.py`, `tests/test_server/test_print_slice.py`

### 2026-12-05 — The Print view slices with CuraEngine's CLI and an explicit Ender-3 Pro settings table [superseded]
- **Decision:** `app/server/core/export/slicer.py::slice_mesh` runs `CuraEngine.exe slice -p -j creality_ender3pro.def.json <PRINT_SETTINGS as -s> -e0 <same as -s> -l model.stl -o out.gcode` with `CURA_ENGINE_SEARCH_PATH` set to Cura's `definitions;extruders`. `PRINT_SETTINGS` fixes the profile: 0.2 mm layers, 0.45 mm lines, 2 walls, 15% cubic infill with `infill_line_distance=9` (0.45*100/15*3), 4 top and 4 bottom layers, `roofing_layer_count=0`, `flooring_layer_count=0`, speeds print/infill 50, walls 25 (inner 50), top/bottom 25, first layer 20, skirt, 1.75 mm filament. The mesh is moved to XY centre 0 and base z=0 (CuraEngine puts the origin at the bed centre and cuts what is below z=0); a mesh over 220 x 220 x 250 mm is refused. Stats: time from the log's "Print time (s)", filament from "Filament (mm^3)" (grams at 1.24 g/cm3), layers from `;LAYER_COUNT:`.
- **Why:** the CLI does not evaluate Cura's formulas (see 2026-12-01), the gcode's `;TIME:` is a placeholder (6666) and its `;Filament used:` header is 0 (the real value is only in the log). A 20 mm cube slices in 0.12 s: 100 layers, 1091 s, 1205 mm (3.6 g).
- **Rejected:** driving the Cura GUI or reading Cura's own profile files - the engine run is scriptable and needs only the install folder.
- **Supersedes / superseded by:** extends 2026-12-01 below; superseded by [the Ender-3 V3 SE entry above](#2026-12-05--the-print-view-slices-the-ender-3-v3-se-with-settings-resolved-from-curas-own-definitions) (printer and hand list both replaced)
- **Source:** `docs/plans/active/F-VIEWMODES-model-pieces-print.md`, `tests/test_server/test_print_slice.py`

### 2026-12-01 — An identical city build joins the one already running
- **Decision:** `app/server/core/export/export_tasks.py::start_export_task` passes the city body's sorted
  JSON as `join_identical`, so a second request for the same model gets the running task's id.
  Other formats never join: their download pops the task.
- **Why:** two identical Breckenridge builds ran at once (viewer and Download a moment apart),
  doubling the wait.
- **Rejected:** deduplicating in the client only: the cause there was not pinned down, and the
  server check covers every caller.
- **Supersedes / superseded by:** —

### 2026-12-01 — The print-time estimate assumes 3 mm3/s of plastic, measured against CuraEngine
- **Decision:** `app/server/core/export/preflight.py::FLOW_MM3_S` is 3.0 (was 8.0). The filament part of
  the estimate (shell + 15% of the rest, 1.24 g/cm3) is unchanged.
- **Why:** three Breckenridge puzzle pieces (r0c0, r1c1, r2c2) sliced in CuraEngine 5.12 with the
  Ender-3 Pro definition and the app's own assumptions (0.2 mm layers, 15% cubic infill, two 0.45 mm
  walls) averaged 3.5, 3.1 and 2.5 mm3/s. At 8.0 the app said 18.1 / 11.8 / 5.5 h where Cura said
  42.9 / 31.9 / 20.0 h. Plastic agreed within 5-11% (app 521 / 339 / 160 cm3, Cura 545 / 358 / 177),
  so only the rate was wrong. 8 mm3/s is near the nozzle's peak, not a print's average: walls run
  at half speed, and travel, retraction and acceleration add time with no plastic.
- **Rejected:** a per-feature time model (walls, skin, infill at their own speeds) - one constant
  is within the spread of the three pieces, and the panel already labels the figure "rough".
- **Caveat:** the CuraEngine CLI does not evaluate Cura's setting formulas, so derived values
  (`infill_line_distance`, `top_layers`, speeds) must be passed explicitly or it slices at raw
  defaults (about 44% fill here).
- **Supersedes / superseded by:** - / -

### 2026-12-01 — OSM city layers are fetched raw and stored per bbox; simplify tolerance and min_area apply on read
- **Decision:**
  - `app/server/core/city/city_data.py::get_city_layers` asks Overpass at `RAW_TOLERANCE` / `RAW_MIN_AREA` (0 / 0: unsimplified, no area filter) and stores the layers under `city_data.py::raw_cache_key` (`_write_raw` merges new layers into a current raw entry).
  - The request's tolerance and min_area are applied by `city_lookup.py::derive_city_payload` and the result is written under the request's own key, as before.
  - `city_lookup.py::lookup_city_layers` serves any request from entries at the same or an enclosing bbox with tolerance and min_area no larger than requested (raw always qualifies; entries written under their own settings before this still do). It now gathers layers across several such entries and fetches only layers none has.
  - `/api/cities/cached` (`app/server/routers/cities.py::check_city_cache`, `city_lookup.py::city_cache_state`) reports `cached` true when any such entry exists, and adds `source_key`.
- **Why:** the key was bbox + tolerance + min_area, so Breckenridge cached at min_area 1200 was refetched in full (9 layers, minutes of Overpass) when the app asked for 5; an entry coarser than the request cannot be refined. Fetching raw makes every later setting derivable (seconds of shapely).
- **Rejected:**
  - A bbox-only key with no settings in it — the existing key and params-sidecar scheme already finds finer entries, so old entries keep working and nothing is rewritten.
  - Fetching at the first request's settings — the cause of the bug.
- **Cost:** the raw entry holds every small building and unsimplified outline (larger file; height enhancement runs over all buildings). The fetch dissolves touching same-height buildings after the area filter in the old scheme and before it now, so a small building touching a big one merges into it.
- **Supersedes / superseded by:** extends the OSM-derivation bullet of [2026-09-27](#2026-09-27--city-builds-are-fast-through-print-layer-merging-content-keyed-caches-and-no-triangle-in-draped-slabs); superseded by —.
- **Source:** `tests/test_server/test_city_data_cache.py::TestRawFetch`.

### 2026-12-23 — One level pad per building; the top comes from its own lowest ground
- **Decision:** `level_pads` no longer groups touching pads into one cluster level. Each building
  in range (one print layer to 3 mm of drop) gets its own pad at its own lowest ground; a DEM cell
  under two pads takes the lower level. Because a lower neighbour may cut into a building's pad,
  the top is no longer read back from the padded terrain: `build_on_terrain` keeps the unpadded
  heightfield on the `Terrain` (`unpadded`, `pad_min_mm`) and `build_layer` seats each padded
  building with `Terrain.seats` (its lowest ground on the unpadded terrain). Parts on a tower keep
  the ground under them. `_patch_corner_cells` builds its pair key in int64. `report.json`
  `level_ground` drops `clusters`. `MODEL_CACHE_VERSION` 11.
- **Why:** in the Albaicín almost every house touches its neighbours and a block climbs more than
  3 mm (8.3 m at 1:2766), so the cluster level sank the upper houses past the cap and all but the
  lowest were released to the old highest-ground seating: 1 % of sloped Albaicín buildings had a
  pad, and building error grew with the slope (+1.3 m on flat ground to +7 m on 6 m of drop,
  measured against 1 m lidar). Whole Granada went from 6,697 pads (5,894 released) to 12,505 (86).
  Separately, `np.arange` is int32 on Windows with numpy 1.x, so `k * (h * w)` overflowed past
  ~3,700 footprints and put pads under the wrong buildings (cells moved by up to 280 mm).
- **Rejected:** per-building pads still read back from the padded terrain (min rule alone): a
  quarter of Granada's padded buildings came out short, by up to the step to their neighbour,
  because at 2.8 m cells a narrow house's cells are all shared with lower neighbours.
- **Supersedes / superseded by:** refines 2026-10-23 below (its clusters and cluster release).
- **Source:** `claude/scripts/albaicin_error_breakdown.py`, `pads_repro.py`; renders in
  `claude/renders/2026-12-23-albaicin-surface/`.

### 2026-10-23 — Buildings on slopes stand on level pads cut into the terrain heightfield, option `level_ground` (default on)
- **Decision:** before the terrain TIN is built, `city2stl/citymodel/on_terrain.py::level_pads` flattens the
  heightfield under every extruded footprint (buildings, churches, towers; not parts on a tower,
  not landmark-replaced) whose ground drops 0.1 mm (one print layer) to 3 mm (`PAD_MAX_DROP_MM`)
  to the lowest ground under it. The flattened cells are every DEM cell that corners a bilinear
  patch touching the footprint (`_patch_corner_cells`), so `Terrain.sample` is exactly level under
  the whole footprint (the terrace reaches up to one cell past the wall). `build_layer`,
  `_roofed` and `merge_flat_roofs` are unchanged: with lo == hi on the flattened terrain the old
  rule (top = highest ground + height) already gives pad + height, and flat roofs on one terrace
  merge. Pads sharing cells form a cluster at its lowest level; a building the cluster would sink
  deeper than 3 mm is released to the old seating and clusters are formed again. Roads and green
  sample the same terrain, so they follow the terrace. Request field `level_ground` (default true
  in the city export, false in `build_on_terrain` for other callers); `MODEL_CACHE_VERSION` 8,
  the flag is also in the model key.
- **Why:** OSM height is measured from the lowest touching ground, so adding it to the highest
  ground printed a building up to the slope drop too tall on its downhill side (40 % at Granada).
  User approved the terrace look (mockups 2026-10-23-satparts-plinth, 03 and 04).
- **Rejected:** boolean cut of a pit in the finished terrain solid — draped layers would float
  over the hole; a fixed 0.4 mm footprint buffer — on a 1 mm grid the bilinear samples at the wall
  would still mix unflattened cells and the wall would be short.
- **Supersedes / superseded by:** refines the 2026-09-26 "features seated on the DEM" rule for slopes (kept when the option is off).
- **Source:** [../plans/active/F-PLINTH-building-plinths-on-slopes.md](../plans/active/F-PLINTH-building-plinths-on-slopes.md)

### 2026-10-17 — The lidar tree canopy is an opt-in `trees` layer, built only where a vegetation survey covers the box
- **Decision:** `city2stl/canopy.py` rebuilds the study's canopy: nDSM from the first
  vegetation-capable provider (`TREE_PROVIDERS`: REDIAM MDHN, IGN LiDAR HD, ČÚZK DMP, USGS 3DEP;
  CNIG MDSn left out, it models buildings only) > 2.5 m, outside buildings buffered 2 m, inside
  OSM green or ExG > 0.115 (chromaticity 2g − r − b, satellite ~1 m, skipped without an image);
  depinch, open 0.8 mm, drop < 1 mm², fill holes < 0.5 mm²; heights clipped 30 m, gaussian
  0.4 mm; one solid per area, heightfield TIN 0.25 mm, outline simplified 0.3 mm, bottom 0.6 mm
  below the terrain; `trees` is last in `LAYER_PRIORITY`, so it is cut by every other layer.
  Preview variant: TIN 4 mm, outline 1.6 mm, crowns < 10 mm² dropped. The export builds it only
  with `layers.trees.enabled: true`; off (with `report.layers.trees.off` = the reason) where no
  survey covers the box. Own cache key (`CANOPY_VERSION`), no `MODEL_CACHE_VERSION` bump.
- **Why:** F-DETAIL D3. Outline at 0.2 mm gave about 25 % more faces than the study on the same
  area; 0.3 mm is 4 % above. Granada, OSM green only: 38.2 ha, 1,274 solids, 172k faces, all
  watertight, about 20 s; preview 7.3x fewer faces.
- **Rejected:** on by default — doubles Granada's faces; the user's D5 switch decides.
- **Open:** ExG formula and threshold unverified on real imagery (not cached on KO).
- **Supersedes / superseded by:** builds on the study entry below.
- **Source:** [../plans/active/F-DETAIL-survey-detail.md](../plans/active/F-DETAIL-survey-detail.md) D3.

### 2026-10-17 — Granada detail study: lidar tree canopy is worth adding, REDIAM lidar roofs are not, a hand-modelled landmark can be merged but is not shipped
- **Decision:** none of the three experiments ships yet. Tree canopy from lidar is the one
  worth a plan; lidar roofs from REDIAM are refused; merging a hand-modelled landmark stays
  manual.
- **Why:** measured on Granada (outputs in `output/detail_study/`, each with a `results.md`):
  - Trees (exp2): about 372k faces and 37 ha of canopy that OSM does not map.
  - Lidar roofs (exp3): REDIAM MDHN 2020–21 is a vegetation-height model. It suppresses
    classified buildings (p90 8.9 m against CNIG 14.6 m on the same footprints, 17 % of
    building cells nodata), so the roofs it gives are too low.
  - Thingiverse merge (exp4): the swap of a hand-modelled Alhambra into the plate works
    (`granada_merged.3mf`, method A and B compared). Registration of the downloaded model
    and its CC BY-SA licence are the hard parts, not the geometry.
- **Rejected:** REDIAM MDHN as a roof or building-height source — it is not a surface model
  of buildings. The CNIG MDSn edificación layer is used instead (see
  [building-heights.md](building-heights.md)).
- **Supersedes / superseded by:** —
- **Source:** session 2026-10-17; three-way diff in `output/detail_study/exp1_diff/`.

### 2026-10-14 — Puzzle pieces are cut for FDM fit: 0.45 mm clearance, rounded corners, bevelled bottom
- **Decision:**
  - Default clearance 0.45 mm per side (server `app/server/core/export/puzzle.py::DEFAULT_CLEARANCE_MM`,
    the Extrude panel, presets, settings and the SDK).
  - Every convex corner of a piece outline is rounded, radius 0.5 mm
    (`numpy2stl/src/numpy2stl/applications/puzzle.py::jigsaw_outlines` `corner_radius`).
  - Each piece's bottom edge gets a 0.4 mm x 45 degree bevel, on both cut paths
    (`heightfield_pieces` `chamfer`; `make_jigsaw_cutters` via `chamfered_prism`).
  - A fit-test coupon (`app/server/core/export/puzzle.py::fit_test_mesh`, `POST /api/export/fit-test`,
    *Fit test* button) prints five joints at 0.20 / 0.30 / 0.40 / 0.45 / 0.50 mm.
  - A fourth knob shape, `notched`, and the default (`app/server/core/export/puzzle.py::DEFAULT_KNOB_SHAPE`,
    the panel's first option): a rectangular tab as wide as the fit rule allows less a 5 %
    corner margin (about 60 % of the edge). Knob depth defaults to 0.15 x the smallest piece.
    User: "I prefer notched". Pieces no longer lock sideways; the wide tab carries the load.
- **Why:** the user's pieces "require a lot of sanding" on an FDM printer (0.4 mm nozzle, PLA).
  0.3 mm per side is at the tight end for FDM; nothing compensated for elephant's foot; sharp
  tongue corners met groove inside corners that print rounded. The user chose all four fixes.
  A printer's real fit varies, so the coupon measures it instead of guessing a second time.
- **Rejected:** a full classic jigsaw outline as the default — "too complex", it prints poorly
  at small piece sizes. Raising clearance further — loose joints on well-tuned printers; the
  coupon covers that case.
- **Supersedes / superseded by:** —

### 2026-10-02 — Buildings print as drawn: no widening, no gap closing, no merged-outline smoothing
- **Decision:**
  - Extruded footprints (buildings, churches, towers) are never widened, and none is dropped
    for its size (`city2stl/citymodel/geometry.py::feature_polygons`).
  - `merge_flat_roofs` merges only touching footprints in one print layer
    (`LayerStyle.min_gap_mm` = 0) and does not simplify the merged outline
    (`outline_tol_mm` = 0). Both stay available as layer overrides.
  - Pre-flight reports `thin` (footprints under `min_width_mm`) with a warning that they
    print as drawn.
  - Line features (walls) are still buffered to at least `min_width_mm`.
  - `MODEL_CACHE_VERSION` 5.
- **Why:**
  - User: "The red area is still wrong, why do we need the widening, buildings touching to
    make blocks should be large enough"; chose "Keep as drawn" for lone thin buildings and
    "Keep gaps as drawn" for yards.
  - Measured on the Philadelphia block (`claude/scripts/block_simplify.py`) against raw OSM:
    - With cluster widening, about two thirds of the added area (+17 %) came from 6 lone
      sheds grown to 0.8 mm. The rest was rear yards closed by the 0.4 mm gap rule.
    - Now: IoU 0.978, +0.7 % / −1.1 % area, largest deviation 0.05 mm.
- **Rejected:**
  - Widening across only — still blobs at 0.15 mm.
  - Dropping thin buildings — they disappear.
  - Closing sub-nozzle gaps — the slicer decides what a 0.2 mm gap prints as.
- **Supersedes / superseded by:** supersedes [2026-10-02 — Buildings are widened after the flat-roof merge](#2026-10-02--buildings-are-widened-after-the-flat-roof-merge-and-only-where-their-footprint-cluster-is-too-thin-superseded).

### 2026-10-02 — Buildings are widened after the flat-roof merge, and only where their footprint cluster is too thin [superseded]
- **Decision:**
  - `city2stl/citymodel/geometry.py::feature_polygons` no longer widens extruded footprints and
    keeps any non-empty one.
  - `build_layer` widens after `merge_flat_roofs`: merged outlines by `widen_thin`, the
    rest by `widen_thin_clusters`. A footprint is widened only when its cluster (every
    footprint within `min_gap_mm`, any height) is narrower than `min_width_mm`.
  - Height caps use `print_widths` (the width as printed).
  - Pre-flight counts thin footprints as an upper bound.
  - `MODEL_CACHE_VERSION` 4.
- **Why:**
  - User, looking at one Philadelphia block before and after (`claude/scripts/block_simplify.py`):
    "The red outlines dont look like very good approximations of the gray areas"; chose
    "Merge first, then widen".
  - 5 m rowhouses are 0.2 mm at 1:24 000, so 52 of 66 buildings were each grown 0.3 mm on
    every side, into the street.
  - Same block, against raw OSM: IoU 0.677 → 0.846; added area +47 % → +17 %; lost area
    0.2 % → 0.9 %; largest deviation 0.89 → 0.58 mm; buildings widened 52 → 6.
  - `merge_flat_roofs` widens merged outlines before its `MIN_FOOTPRINT_MM2` test. With
    unwidened input, a group of sheds under 0.3 mm² was dropped while its members counted
    as merged; four buildings of the block vanished.
  - Mixed-height rows do not merge (different print layers) but print as one footprint, so
    widening them by cluster is what the union needs.
  - What is left is by design: gaps under 0.4 mm close (rear yards), and lone sheds widen to
    0.8 mm.
- **Rejected:**
  - Widening across only — neighbours still overlap.
  - A 0.4 mm minimum — single-line walls are fragile.
- **Supersedes / superseded by:** superseded by [2026-10-02 — Buildings print as drawn](#2026-10-02--buildings-print-as-drawn-no-widening-no-gap-closing-no-merged-outline-smoothing); refines the printability bullet of [2026-09-27 — Every mesh export runs the terrain stage, then the city model](#2026-09-27--every-mesh-export-runs-the-terrain-stage-then-the-city-model).

### 2026-09-29 — Cold city builds: tiled terrain TIN, prepared point tests, threaded simplify; assembly stays sequential
- **Decision:**
  - `numpy2stl/src/numpy2stl/processing/decimate.py::heightfield_tin` cuts grids larger than 128 px into tiles that share their edge pixels, refined on 4 threads. Same error bound, conforming seams, ~1 % more vertices on the seams.
  - `city2stl/citymodel/terrain.py::Terrain.cells_inside` prepares the polygons before `shapely.contains_xy` over a geometry array.
  - `city2stl/citymodel/on_terrain.py::build_on_terrain` simplifies the merged model and the parts on 4 threads.
  - `city2stl/citymodel/meshops.py::_separate_contacts` groups vertices with a lexsort of the float32 bits and builds fan centres with `bincount` over the touching faces only.
  - Puzzle and export zips: chunk-formatted OBJ / 3MF rows (`numpy2stl/src/numpy2stl/io/writers.py::_rows`), OBJs streamed into the zip, the 3MF stored (already compressed), zlib level 1.
  - `city2stl/citymodel/on_terrain.py::assemble_model` keeps the sequential "layer − claimed, claimed + layer" loop.
- **Why:** profile of Granada (24 k buildings, cache off), 2026-09-29:
  - TIN: the refinement ends in ~17 passes that add < 1,500 vertices each but re-triangulate all 225 k (~0.65 s per pass). Tiled: 19 s → 7 s.
  - Cartagena waterways: unprepared `contains_xy` walked every edge of 20 k-vertex coastline polygons for each candidate cell. 10 s → < 0.1 s.
  - Simplify 22 s → 10 s. `_separate_contacts` 3.5 s → 0.4 s per call (same moves to 1e-13 mm).
  - Assembly measured on the captured Granada layer solids: current loop 19 s (after the contacts fix). One batch union of all layers 5 s alone; per-part subtraction chains without the growing union 34 s; threads no gain (manifold3d holds the GIL); batching small layers into one union no gain.
- **Rejected:**
  - Qhull incremental Delaunay for the TIN tail: 3.3 s to build, 0.7 s per small addition, slower than Triangle's full rebuild (0.3 s).
  - Adding every out-of-bound pixel (or its neighbours) in late TIN passes: flips create new misses, the tail stays 19–34 passes.
  - Rebuilding the merged model from simplified parts: shared surfaces simplify differently on each side and no longer cancel.
- **Supersedes / superseded by:** —
- **Source:** `tests/test_server/test_reference_cities.py` (regression set, same session); profiler `Code/claude/scripts/profile_city.py`.

### 2026-09-29 — The reference-city regression set runs on real terrain and gates puzzle volume
- **Decision:** `tests/test_server/test_reference_cities.py` (`pytest -m slow`) rebuilds Cartagena, Granada + Alhambra and Breckenridge through the export task, model cache off, test mode off. It fails on a non-watertight STL, a puzzle keeping < 99 % of the volume or an open piece, and faces ±15 % / volume ±3 % against `tests/test_server/reference_cities_baseline.json`. Time is logged (`output/regression/reference_cities.jsonl`), not asserted. `app/server/core/export/puzzle.py::volume_check` puts `kept` and `open_pieces` in every puzzle report; `build_check` warns below 99 %.
- **Why:** F-CITYMODEL success criterion (≥ 99 % volume). Its first run found a real crash (`merge_flat_roofs`: GEOS side-location conflict after mitre closing + simplify, fixed with `make_valid`) and that under test mode `/api/terrain/dem` returns a synthetic gradient, so a regression set inside pytest must switch test mode off.
- **Rejected:** asserting build time — machine-dependent.
- **Supersedes / superseded by:** —

### 2026-09-27 — Every mesh export runs the terrain stage, then the city model
- **Decision:** one two-stage pipeline for every mesh export (terrain STL/OBJ/3MF, preview, puzzle, city model).
  - Terrain stage (raster), `app/server/core/export/export.py::terrain_stage`: DEM source/merges, composite or edited values, curve edits, 3×3 median, river/lake carve, sea-level cap, scale, label, contours → one heightfield.
  - Feature stage (vector), `city2stl/citymodel/on_terrain.py::build_on_terrain`: extrudes / drapes / cuts OSM features on that heightfield and merges in 3D.
  - "Terrain only" = the city model with no feature layers.
  - Composite `osm_*` building / road / wall / waterway channels are 2D-preview and ML only; `app/server/core/export/export_params.py::mesh_composite_layers` drops them from mesh exports (client filters them again). The legacy merge panel is gone.
  - The city task resolves its DEM through the same request path as other exports (`app/server/core/export/export_params.py::ExportContext`), not the raw handle.
  - River/lake carve runs after the 3×3 median (a 1 px river does not survive the median).
- **Why:** the user asked "are we using the composite pipeline to get to the 3D obj" and chose two stages. One route keeps scale, watertightness and simplification consistent; buildings in both the composite and the city model would print twice.
- **How to apply:** new terrain modifiers go in the terrain stage (raster); new features go in the city model (vector).
- **Rejected:** keeping building/road rasters in the mesh path — pixel checkerboard, double printing, second scale rule.
- **Supersedes / superseded by:** refines [2026-09-04 — Every export format goes through one mesh path](#2026-09-04--every-export-format-goes-through-one-mesh-path).
- **Source:** decisions.md 2026-09-26 F-ARCH entry (2026-09-27 bullet); [F-ARCH plan](../plans/active/F-ARCH-consolidation.md) "one two-stage mesh pipeline"; reference renders in [city SOP](../guides/city-stl-and-puzzle-sop.md) and [large-region SOP](../guides/large-region-sop.md).

### 2026-09-27 — City builds are fast through print-layer merging, content-keyed caches and no Triangle in draped slabs
- **Decision:**
  - Flat, ground-standing buildings whose absolute top rounds to the same 0.1 mm layer and whose outlines are < 0.4 mm apart merge into one prism (closing 0.2 mm, simplify 0.1 mm): `city2stl/citymodel/geometry.py::merge_flat_roofs`.
  - Caches for layer polygons, layer unions, terrain TIN and the finished model live in the library (`city2stl/model_cache.py`), keyed by content digests plus `city2stl/model_cache.py::MODEL_CACHE_VERSION` (bump on any geometry change).
  - Polygons keep their GEOS precision grid through the cache.
  - Draped slabs: qhull Delaunay + GEOS cavity re-triangulation for missed outline edges (`city2stl/citymodel/geometry.py::triangulate_polygon`). Same vertices, so the same face count as Triangle's CDT.
  - Trails are off by default (user); the fetch keeps paths / tracks / signposted footways; `city2stl/citymodel/trails.py::filter_trails` drops trails > 50 % within 60 m of buildings or 6 m of roads.
  - OSM entries at another (tolerance, min_area) are derived locally from a finer / enclosing entry (`app/server/core/city/city_lookup.py::lookup_city_layers`, params sidecar; legacy keys found by probing common values).
- **Why:**
  - Absolute top: two roofs in one print layer print as one surface; the wall between them is invisible.
  - Merge gains are small on real cities (Granada 779 → 580 solids, Cartagena 475 of 3,065 → 229) because the OSM fetch already dissolves touching same-height buildings. The speed came from vectorising (`numpy2stl/src/numpy2stl/core/extrude.py::prisms`, cells_inside 8 s → 0.3 s, assemble_parts) and caching.
  - Granada (23,937 buildings): build 138 → 101 s cold, 8 s unchanged rebuild; 3MF 31 → 5 s; puzzle 39 → 17 s; OSM at other panel settings 979 s → 2 s.
  - WKB drops the precision grid; grid-less copies made 2 Granada waterway slabs non-manifold.
- **Rejected:**
  - Clipping the terrain TIN to the polygon — robust but 3× the faces and 3-6× slower.
  - Conforming Delaunay by splitting — narrow strips double every round.
  - Caches in app code — the library owns the geometry, so it owns the key.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-27 city build speed entry; [F-CITYMODEL plan](../plans/active/F-CITYMODEL-vector-city-model.md) "build speed".

### 2026-09-26 — The city model is 1 px per mm, true vertical scale, features seated on the DEM
- **Decision:** (user)
  - 1 DEM px = 1 mm by default; 3×3 median on the DEM against blocky upsampling.
  - Vertical: true scale × exaggeration when the bbox diagonal is < 20 km, fit to a target relief above; always overridable. Every layer uses the terrain's vertical scale.
  - Extruded features sit on the highest DEM point under the footprint, with a skirt to the lowest (nothing floats, nothing is buried).
  - Features stay vector (prisms / terrain-following slabs) merged with manifold3d.
  - Simplification bounded by print resolution: terrain 0.05 mm, outline 0.05 mm, snap 0.01 mm.
  - Printability: features narrower than 0.8 mm are widened, extruded heights capped at 8 × footprint width (per-layer overridable); contact vertices separated by 0.001 mm (`city2stl/citymodel/meshops.py::_separate_contacts`) so the welded STL is watertight.
- **Why:** one scale for buildings and terrain; vector merge avoids the raster checkerboard; at 1:3472 a 2 m trail is 0.6 mm wide, below what prints.
- **Rejected:** rasterising features into the heightfield — checkerboard edges and a second scale rule.
- **Supersedes / superseded by:** replaces the old `generate_city_3mf` mesher and the height-strip puzzle.
- **Source:** decisions.md 2026-09-26 F-ARCH entry; [F-CITYMODEL plan](../plans/active/F-CITYMODEL-vector-city-model.md).

### 2026-09-04 — Every export format goes through one mesh path
- **Decision:** `/api/export/{stl,obj,3mf}` share `app/server/core/export/export.py::_prepare_export_mesh` and `app/server/core/export/export.py::_mesh_response_headers`; the background pipeline (`app/server/core/export/export.py::_run_export_pipeline`) repairs every format. `X-Watertight` / `X-Face-Count` are measured after repair on all three.
- **Why:** the copies had drifted — OBJ and 3MF skipped label engraving, contours and trimesh repair, so the same request gave a different model per extension.
- **How to apply:** anything that changes the exported heightfield goes in the shared path, never in one format's branch.
- **Rejected:** deleting the direct routes — unreachable from the client but documented API, and one shared helper keeps them correct.
- **Supersedes / superseded by:** refined by [2026-09-27 — Every mesh export runs the terrain stage, then the city model](#2026-09-27--every-mesh-export-runs-the-terrain-stage-then-the-city-model).
- **Source:** decisions.md 2026-09-04 entry.

### 2026-09-04 — DEM preparation had three geometry defects, all fixed in v1
- **Decision:** in `app/server/core/export/export.py::_prepare_dem_array`:
  - Sea-level cap is `np.maximum(im, 0)` (was `np.minimum`, which flattened all land).
  - Meshes are built with `floor_val=0.0`, so `base_height` is a real thickness.
  - Exaggeration is applied after min-max normalisation: relief = `model_height × exaggeration` mm.
  - The function returns source extents in metres; contour callers pass `model_height × exaggeration`.
  - Client: `_describeFailure` reads FastAPI `detail` (string or 422 list).
- **Why (measured on a synthetic ridge −460 … +500 m):** cap on → 46.0 % flat, matching the 46.0 % below sea level; 30 mm relief on 5 mm base → 35.00 mm, floor at 0; 1× / 2× / 3× → 30 / 60 / 90 mm (all were 30 mm). A positive constant cancels through normalisation, so reordering the clamp could not fix it.
- **Safe because:** label engraving, contours and puzzle slots already clamp at ≥ 0.1 mm.
- **Rejected:** porting v2's throwing `request()` — v1's `{data, error}` contract is checked at every call site; a rewrite for no behaviour change. (v2 has since been retired.)
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-04 "three geometry defects" entry.

### 2026-09-04 — A wall's width comes from its barrier kind
- **Decision:** `city2stl/registration/osm_water.py::BARRIER_WIDTH_M` gives `city_wall` 6 m and `wall` 1.5 m, used only after a way's own width tag. City walls stay in the registration reference.
- **Why:** 650 wall ways across Old San Juan, Cartagena, Granada and Prague carry one width tag (0.4 m). `barrier=city_wall` averages 300 m/way (San Juan) and 854 m (Cartagena) vs ~45 m for `barrier=wall`. City walls are large, distinctive and correctly placed — what registration wants.
- **Rejected:** filtering city walls out of the reference.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-04 wall-width entry.

### 2026-09-04 — Courtyards are holes, bridged into the exterior before ear clipping
- **Decision:** interior rings are kept. The old OSM mesher spliced them into the exterior along a mutually visible cut (exterior forced CCW, holes CW, largest hole first), with a tolerance-based vertex compare.
- **Why:** the mesher took only `coordinates[0]`, so every cloister and light well in every city printed solid. GeoJSON producers ignore the winding rule, so orientation must be forced. Verified watertight: solid 36000.0, one hole 32000.0, two holes 31360.0 mm³.
- **Rejected:** trusting input winding — the first bridged ring added area.
- **Supersedes / superseded by:** the old mesher (city2stl mesh.py) is gone; the city model now extrudes shapely polygons with holes ([2026-09-26 city model](#2026-09-26--the-city-model-is-1-px-per-mm-true-vertical-scale-features-seated-on-the-dem)).
- **Source:** decisions.md 2026-09-04 courtyards entry.

### 2026-09-04 — Rings are sanitised before triangulation, because Triangle faults instead of raising
- **Decision:** every ring is cleaned first: drop non-finite points, collapse duplicates within 1e-3 mm, reject < 3 points or near-zero area, repair self-intersection with `buffer(0)` keeping the largest polygon. City 3MF export timeout raised to 1800 s.
- **Why:** Seville killed the server twice (Windows access violation in Triangle, exit 139, no traceback); a `try/except` cannot catch a C fault. Repair, not rejection, because courtyard buildings are legitimate. Seville meshing legitimately takes 305 s, Cordoba 598 s (old limit 120 s).
- **Supersedes / superseded by:** the old mesher is gone; the lesson stands — draped slabs no longer use Triangle ([2026-09-27 build speed](#2026-09-27--city-builds-are-fast-through-print-layer-merging-content-keyed-caches-and-no-triangle-in-draped-slabs)).
- **Source:** decisions.md 2026-09-04 degenerate-rings entry.

## 2026-10-17: Bulk JPEG caches live outside OneDrive (`MAP2STL_IMAGES`)

- **Decision:** the regenerable JPEG caches are read and written under `$MAP2STL_IMAGES` when it is set,
  through one helper, `geo2stl.cache.image_dir(default, *kind)`. Unset, the old in-tree paths are used.
  - Layout: `roof_tiles/`, `tiles/<provider>/`, `satellite/<region>/tiles/<scene>/`, `commons/<region>/`.
  - Callers: `roof_tiles.CACHE`, `imagery.default_tile_cache_dir`, `commons_photos.img_dir` (scripts 13, 16, 17),
    `20_satellite_heights.py`.
- **Why:** 34,508 JPEGs (1.12 GB, 33,480 of them under 100 KB). OneDrive's cost is per file, so the upload and
  download churn broke builds, git and pip (file handles, cloud-only placeholders). None of it needs a backup:
  it all refetches.
- **Rejected:** a junction (hides the move from the code, breaks on the other PC); `%LOCALAPPDATA%` (the Claude
  desktop app is MSIX-sandboxed and silently redirects writes); folding it into `MAP2STL_CACHE` (that is the array
  cache and is wanted separately).
- **Reviewed outputs** (benchmark and region-report renders, review thumbs, mockups; about 100 MB) are not
  regenerable cheaply, so they stay in OneDrive as a few zips, one per run.
- **Each PC** sets its own `MAP2STL_IMAGES` (here `C:/Users/eac84/data/map2stl-images`). Without it the app still
  works and refetches into the old folders.

### 2026-12-05 - the viewer's finished-model build writes only the parts file, reports per layer, and is cancelled when superseded
- **Decision:** the Extrude viewer's background build sends `preview_only: true` and no `puzzle`; `run_city_model` then builds the model and writes only the `.parts` file (no STL/3MF zip, no puzzle cut, no `report.json`). `build_on_terrain(progress=)` reports before the terrain, each layer, assembly and simplify (mapped to 30-75 %). A new viewer build cancels the previous task (`POST /api/jobs/{id}/cancel`); the progress callback raises `FetchCancelled` so the build stops between layers.
- **Why:** profiled on Breckenridge (284 s job): the preview's `puzzle` block made every preview run `cut_to_zip` (22-32 s) and write an 84 MB zip the viewer never reads; progress sat at 30 % for 2-3 min; superseded builds ran to the end. Download and Split now still send the full request (zip and puzzle); the model cache key excludes the puzzle, so they hit the cache the preview wrote. `cityFullModelRun` compares requests ignoring `puzzle` / `preview_only` so Download still waits for a running viewer build.
- **Rejected:** a separate preview endpoint (a flag on the same task keeps one code path); cancelling inside a layer's boolean (manifold3d cannot be interrupted).
- **Supersedes / superseded by:** -

### 2026-12-05 - trails cut into the terrain (layers.trails.mode "engraved"), shown as their own part in the Layers view only
- **Decision:** the Trails layer's Cut in mode is the existing `engraved` layer mode (`layers.trails = {enabled, mode: "engraved", offset_mm: depth}`), no new request field: the same ribbons as the raised path (hiking `line_width_m`, downhill pistes `PISTE_LINE_WIDTH_M`), each slab from the ground to 1 mm above it down to `offset_mm` below, so the groove follows the terrain at constant depth; `assemble_model` subtracts it from the terrain. Mode and depth are in the polygon and solid cache keys through the style. The canopy union loses the full-height columns over the trail footprints (`_clear_canopy_under`; the 1 mm cut alone would leave crowns overhanging the groove); `canopy.py` is untouched. The UI calls it "Cut in" (default 0.6 mm, 0.2-3 mm slider).
- **Layers view:** the printed STL / 3MF keeps one terrain body. Only the viewer's `.parts` file splits the terrain faces whose centre lies in a cut footprint into parts named `trails` and `water` (`citymodel/build.py::viewer_parts`), so the existing palette, legend rows and switches work and Water now has a row where it is carved. Hiding such a part leaves a hole in the view only.
- **Rejected:** a flat cut at the trail's lowest point (a trench on a slope); a raised-then-subtracted ribbon as a separate part (it would print as an object); splitting the terrain in the printed model (breaks the one-body terrain and the 3MF parts).
- **Supersedes / superseded by:** -

### 2026-12-12 - puzzle knob shape `legacy` reproduces the square notch printed before 2026-09-27
- **Decision:** `knob_shape: "legacy"` (UI "Square notch (April 2026)") cuts the joint of the old numpy2stl `make_puzzle_pts` (commit 40d88c1, called from `notebooks/dem_helpers.py` as `make_puzzle_model(width, b=200, m=50, base_n=10)`, `tol=0.4`): every interior edge keeps a fixed corner margin `knob_margin_mm` (default 50), so the slot is `edge length - 2 x margin`, the tab is `2 x clearance` narrower, both `knob_depth_mm` deep (default 10, not reduced by the clearance), and there is no clearance strip: neighbours touch along the rest of the edge. Square corners only if the request sends `corner_radius_mm: 0` (and `chamfer_mm: 0`, `clearance_mm: 0.4` for an exact copy). A margin leaving a slot under 10 mm falls back to edge / 4. `knob_width_mm` is ignored. Code: numpy2stl `jigsaw_outlines(knob_margin=)` / `_legacy_half_width`, `app/server/core/export/puzzle.py::knob_size` / `legacy_margin`, `puzzle-cuts.js::legacyHalfWidth`.
- **Why:** the 2026-09-27 rewrite changed the joint (groove grown by the clearance plus an edge strip, other default sizes), so a piece re-exported today no longer fits a region printed in April 2026. Measured on the printed G-code (first-layer outer wall, centre line 0.2 mm inside the part): `Map_files/WestAmerica/CE3_WestAmerica_2_2.gcode` tab 98.8 / slot 100.4 = 99.2 / 100.0 designed, depth 10; across all 9 regions slot = edge - 100 (+0.4 wall offset): about 80 on the ~180 mm edges (Amazon, Hawaii, mass), 67.0 on Galapagos' ~166 mm pieces. One width for every edge would have been wrong on non-200 mm grids.
- **Rejected:** reusing `make_puzzle_pts` itself (its own grid rule and border snapping do not take the app's cut edges); a fixed knob width (the margin, not the width, was constant).
- **Supersedes / superseded by:** -

### 2026-12-12 — A puzzle piece, tab included, fits the bed
- **Decision:**
  - A piece's footprint is its cell plus one tab per axis (the checkerboard tongue rule never
    puts two tongues on one axis of a piece). That footprint must stay within the piece limit:
    the City "Largest piece" field, else the bed's short side less 5 mm (215 mm on the Ender
    220) (`app/server/core/export/puzzle.py::piece_limit`, `PIECE_MARGIN_MM`).
  - The grid is chosen so every cell leaves room for at least a 10 mm tab
    (`plan_grid`, `MIN_TAB_MM`): cell = limit - 10.
  - An axis whose length already fits the piece limit is not cut: one piece, no tab on that
    axis; n = 1 if size <= limit else ceil(size / (limit - 10)) (user 2026-12-13). Server
    `plan_grid` and client `print-scale.js::piecesNeeded` apply the same rule.
  - The tab depth is the recommended 15 % of the piece, capped to the room left
    (`fit_depth`), never under 10 mm. A shallower notched tab gets wider, since its width is
    whatever the fit rule leaves. Example: a 600 mm model is 3 x 3 cells of 200 mm with
    15 mm tabs (not 30 mm), 215 mm pieces.
  - The automatic tab is at most 15 mm deep (`MAX_TAB_DEPTH_MM`, the user's choice): at 15 % of
    a 177 mm piece (26.5 mm) the corner rule left two tabs only 25 mm wide; capped, they are
    about 48 mm. A typed depth may go deeper.
  - No tab is wider than 100 mm (`MAX_TAB_WIDTH_MM`, the user's choice; two tabs on an edge
    are at most 50 mm each): the fit rule alone
    gave a 148 mm tab on a 200 mm cell. Legacy is not capped (its width follows its margin).
  - `legacy` keeps its fixed 10 mm depth (it must mate with April 2026 prints). A hand-picked
    terrain grid whose cells are already over the limit keeps the full tab: no depth makes it fit.
  - The client preview mirrors this (`print-scale.js::piecesNeeded`, `defaultPieceMm`;
    `puzzle-cuts.js::knobSize` `limitMm`).
  - Two or more tabs on an edge are spaced evenly (`numpy2stl...puzzle::tab_centres`,
    client `puzzle-cuts.js::tabCentres`): the solid strips between grooves equal the corner
    necks left beside the perpendicular edges' grooves. At 1/4 and 3/4 a 177 mm Granada piece
    with 48 x 15 mm tabs hung its corner block on a 4 mm neck; spaced evenly every strip is
    about 16 mm, with no new constant and the same tab size (user, 2026-12-13, "space evenly";
    rejected: capping the width so the neck is at least the depth, which shrank tabs to 28 mm).
    One tab stays centred.
  - `notched` cells of at least 120 mm (`TWO_TABS_MIN_MM`) get two tabs per shared edge
    (`tabs_per_edge`, spec override 1..4), both pointing the same way and spaced evenly (see the next
    bullet), each at most `0.9 * (cell / 2) - 2 * depth - 4 * clearance` wide (user chose option C:
    same direction, which keeps the one-tab-per-axis bed fit). A 600 mm model: 3 x 3 cells of
    200 mm, 15 mm deep, two 50 mm tabs per edge (58.2 before the 100 / 2 cap) (`knob_size`, numpy2stl `jigsaw_outlines`).
- **Why:** the grid used to ignore the tab, so a 200 mm cell with the new 30 mm notched tab
  printed 230 mm wide on a 220 mm bed. Choices from the user: limit bed - 5 mm; shrink the tab
  rather than add pieces, down to a 10 mm floor.
