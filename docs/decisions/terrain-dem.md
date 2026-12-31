# Terrain and DEM

DEM sources, the DEM cache key, availability, and how empty or uncovered DEMs are reported. Related: [projections-raster.md](projections-raster.md), [mesh-pipeline.md](mesh-pipeline.md).

### 2026-12-23 — WorldCover tiles are read 16 at a time; one box is one key
- **Decision:** `geo2stl/worldcover.py::fetch_worldcover` reads its tiles on a `ThreadPoolExecutor` (`MAX_WORKERS` 16, `workers=1` keeps the old
  sequential path), each worker doing `_read_tile` (`_tile_exists` HEAD, then `_read_block`); blocks go to fixed slices, so the grid does not
  depend on finish order. A tile that fails (not 404) still raises, so the caller falls back to EE instead of caching a hole. GDAL gets
  `GDAL_HTTP_MULTIPLEX`, `GDAL_HTTP_VERSION=2`, `VSI_CACHE`. `geo2stl/sat2stl.py::_bbox_key` rounds N/S/E/W to 1e-6 and is used by the
  `perf_step` key and the cache hash (format unchanged, `14.0_-6.0_...`, so existing cache files stay valid).
- **Why:** click-through audit: Colombia 124 s, Mexico 157 s in `worldcover_aws` (45 and 70 tiles, one after another). Colombia box
  N14 S-6 E-64 W-84 at scale 2221, cold, same machine: 75.8 s sequential, 10.3 s with 16 workers, identical output (996x996, same checksum).
  The second perf entry (`14_-6_-64_-84_2220`, 1.9 s) is a different caller, not a formatting bug: `dem.py`/`hydrology.py` derive the scale with
  `ceil(max_m / dim)` while the water-mask route clamps with `ceil(sqrt(w*h / px_limit))`, so they land 1 m apart; the int-vs-float box was
  only the perf-key text (the cache hash already used floats). The scales stay as each caller computes them; a finer cached image serves a coarser request (`_from_finer_cache`).
- **Rejected:** forcing all callers to one scale (they size grids for different consumers); dropping failed tiles as ocean (would cache holes).
- **Supersedes / superseded by:** extends the entry above.

### 2026-12-23 — ESA WorldCover is read from the public AWS COGs, Earth Engine is the fallback
- **Decision:** `geo2stl/sat2stl.py::fetch_bbox_image` (dataset `esa`) tries `geo2stl/worldcover.py::fetch_worldcover` first:
  v200 2021 3x3-degree COG tiles on `esa-worldcover.s3.eu-central-1.amazonaws.com`, windowed `/vsicurl/` range reads,
  nearest resampling to the EE grid (`grid_shape`: scale m / `M_PER_DEG_LAT` to degrees), tiles stitched, a 404 tile = ocean = class 0.
  A network error falls back to the old EE path (`_ee_download`). Same disk cache, same shape and dtype.
- **Why:** EE sign-in kept expiring and every region open wasted ~24 s on a failing EE call. Granada at scale 10: 199x346, classes 10-60, 4.3 s cold.
- **Rejected:** removing EE — still the fallback; v100/2020 (EE's version) — v200/2021 is the current release, class codes are the same.
- **Supersedes / superseded by:** —

### 2026-12-12 — ESA land cover is refined on the server to the request's grid: satellite edges, then OSM polygons
- **Decision:** `/api/terrain/esa-land-cover` (`refine`, default true; "Sharpen edges",
  `#esaRefine`, saved as `settings.esa.refine`) runs `app/server/core/dem/landcover.py::refine_land_cover`
  on the projected grid: (1) `geo2stl/landcover_refine.py::refine_edges` — pixels within
  ceil(cells px) of an ESA class boundary take the neighbouring class whose local mean
  satellite colour (interior pixels, 8-cell window) is nearest, then a 3x3 majority; interior
  pixels never change; (2) OSM `landuse`/`natural`/`leisure`/`water` polygons
  (`city2stl/fetch.py::fetch_osm_landcover`, new `landcover` Overpass layer, OSM-cached, 20 s
  wait then served without OSM while the fetch finishes) drawn at full grid resolution over
  it, small polygons over large, on boxes up to 25 km diagonal (`OSM_LANDCOVER_MAX_DIAGONAL_KM`,
  the city-layer limit). ESA water (80) and no-data (0) are frozen in both steps so land cover
  never disagrees with the water mask; an OSM built-up polygon does not paint over ESA tree,
  shrub, grass or wetland (`BUILTUP_KEEPS`). The raw `esa_lc` cache is unchanged, so no version bump.
- **Why:** user 2026-12-12, "land cover should also be better resolved", answer "Both".
  Granada at 1000 px (2.8 m/px, 3.6 px per ESA cell): 152 654 px moved by the satellite step,
  90 375 px from 643 OSM polygons; request 1.4-1.9 s warm (satellite 0.7 s, edges 0.7 s,
  OSM read and raster 1.5 s), first OSM fetch about 2 min. Before/after:
  `Code/claude/mockups/2026-12-12-landcover-refined.png`. The first OSM pass let
  `landuse=residential` erase garden trees that both ESA and the image show; it is a zoning
  area, not a cover, hence `BUILTUP_KEEPS`.
- **Rejected:** refining in the browser (`water-mask.js::renderEsaLandCover`) — the composite and
  print read `appState.lastEsaData`, the server response, so a server step reaches both with
  one implementation; global class colour means — town and hillside "tree" differ in colour,
  so means are local with the global mean only as fallback; moving water edges — the water mask
  is a separate layer and would disagree.
- **Supersedes / superseded by:** —

### 2026-12-01 — A refused Earth Engine session is re-initialised once before the download fails
- **Decision:** `geo2stl/sat2stl.py::_ee_download` catches an authorisation error from
  `getThumbURL`, resets the remembered status, re-initialises and retries once; a second failure
  marks the status not authenticated, so the Keys panel stops saying "Authenticated". The water
  notes in `geo2stl/dem.py` now say WorldCover "could not be read from Earth Engine" and that the
  city model still cuts in the OpenStreetMap rivers and lakes.
- **Why:** 2026-12-01 the Keys panel said Authenticated while land cover failed with "Please
  authorize": `initialize_earth_engine` memoises success forever, and the server-side session had
  lapsed.
- **Rejected:** dropping the memo: every tile would pay an initialise round trip.
- **Supersedes / superseded by:** —

### 2026-10-13 — Every DEM source subtracts water, and water subtraction is on by default
- **Decision:** depth scaling and water subtraction have one definition,
  `geo2stl/dem.py::apply_water_and_depth`, and `geo2stl/dem.py::fetch_dem` runs it on the grid
  of every source (local tiles, `h5_local`, every OpenTopography dataset), not only `local`.
  The water mask comes from `geo2stl/dem.py::water_fraction_for_dem`: ESA WorldCover (class 80
  plus class 0) through `geo2stl/sat2stl.py::fetch_bbox_image` (disk cache first, then Earth
  Engine, at no finer than Earth Engine's floor for the box, `geo2stl/dem.py::_ee_scale_floor`);
  without it, the sea in the DEM itself (cells at or below 0 m connected to the edge,
  `geo2stl/water_layers.py::ocean_mask`). When the mask is partial or missing the DEM response
  carries a `source_note` (`WATER_NOTE_SEA_ONLY` / `WATER_NOTE_NONE`) and is not cached, so it
  is redone once Earth Engine is set up. `fetch_local_dem` defaults to `subtract_water=True` and
  the "mountain" preset sets `subtractWater: true`. The composite base layer
  (`fetch_layer_data("local")`) stays raw elevation, and the composite water carve stays off.
- **Why:** user, 2026-10-13, on Europa with SRTMGL1 and `subtract_water=true`: "I don't see that
  the water is subtracted in the extrusion", and "that should be enabled by default". The
  OpenTopography and h5 paths returned the raw grid, so `subtract_water`, `water_scale` and
  `depth_scale` did nothing on them. Measured offline on Europa (cached SRTM15Plus GeoTIFF,
  902 x 578 raw grid, no Earth Engine on this machine): 0 cells lowered before, 195,335 of
  521,356 (37.5 %, the sea) after, by 358 m (5 % of the relief).
- **Rejected:** stitching the local GEBCO store as a water source for OpenTopography boxes:
  15″ and a continental stitch, too heavy for a fallback. Turning on the composite water carve:
  a separate feature the user did not ask for.
- **Supersedes / superseded by:** —
- **Source:** tests `tests/test_server/test_dem_water_subtraction.py`.

### 2026-10-05 — Cosine is the default projection; the satellite image arrives on the DEM's grid
- **Decision:** a region without a saved projection opens with cosine
  (`app/server/routers/settings.py::_default_region_settings`); regions that saved "none" keep
  it. The satellite endpoint asks `geo2stl/sat2stl.py::fetch_satellite_tiles` for
  `degree_grid=True`: the image is sized like the unprojected DEM (lon span : lat span) before
  the endpoint projects it, like every other layer.
- **Why:** checked 2026-10-05 (user asked whether projection does anything). It does: every
  layer request carries it and the server projects terrain, water, borders, hydrology and
  satellite, and a projection change reloads them. But (1) the defaults said "none", so 112 of 125
  regions (all but the 13 with a saved projection) printed stretched east-west by 1/cos(lat): Banff 1.6x, Norway
  2.3x; (2) the satellite image came back in the ground's shape and was then projected again:
  Banff 600 x 235 under the terrain's 600 x 376 (cosine), 600 x 376 under 600 x 600 (none), so it
  was stretched back blurred. After: every layer 600 x 376 / 600 x 600 in a click-through.
- **Rejected:** changing the image for every caller: the deprecated shadow-height provider
  measures pixels on the ground-shaped image, so the default stays.
- **Supersedes / superseded by:** —
- **Source:** tests `tests/test_geo2stl/test_sat2stl_cache.py::test_satellite_tiles_degree_grid`,
  `tests/test_server/test_region_settings.py::TestGetRegionSettings::test_defaults_use_cosine_projection`.

### 2026-10-03 — A box over an OpenTopography dataset's area cap uses the next coarser dataset
- **Decision:** `geo2stl/opentopo.py::dataset_for_area` picks the dataset that covers the box
  (`OPENTOPO_DATASETS[...]["max_area_km2"]`, `"coarser"`: 30 m → 90 m → SRTM15+).
  `fetch_opentopo_dem` uses it, so the DEM route, exports and composites all benefit.
  `/api/terrain/dem` adds `source_note`, shown as a toast.
- **Why:** the North Sea region (saved source SRTMGL1, 3.3 M km²) failed with
  OpenTopography's 400 "maximum area for SRTMGL1 is 450,000 km2". The app only told the user
  to pick another dataset. At ≤ ~1000 px, a box that size is kilometres per pixel, so the
  coarser dataset loses nothing visible.
- **Rejected:** keeping the error — the user can't easily tell which dataset fits.
- **Supersedes / superseded by:** —

### 2026-09-30 — The local H5 DEM is read tile by tile and block-averaged to about 2x the request
- **Decision:** `geo2stl/dem_h5.py::fetch_h5_dem(max_px=…)` reads each 5° tile in row bands and
  sums k x k blocks into the output (mean), so the longer side is about `max_px`;
  `fetch_layer_array` asks for 2 x `dim`. Without `max_px` it still returns the native crop.
- **Why:** the Amazon region (40° x 34°) built a 48,000 x 54,000 int16 mosaic and a float64 crop
  (~20 GB) before shrinking to 600 px, and the server died. Now 8 s and 128 MB peak.
- **Rejected:** keeping every k-th pixel (strided hyperslab read, 2.7 s) — it aliases: at k = 8
  it differs from the block mean by 13 m on average and up to 223 m.
- **Supersedes / superseded by:** —

### 2026-08-30 — DEM cache defaults live in exactly one module
- **Decision:** `map2stl/app/server/core/dem/dem_cache.py::DEM_SETTING_DEFAULTS` is the only place DEM cache-key defaults are written. Clients send their DEM settings verbatim and the server fills gaps.
- **Why:** the session client had a fourth copy that disagreed on `maintain_dimensions`, so every settings-only city export missed a DEM that was on disk.
- **Rejected:** a local default list on any caller.
- **Supersedes / superseded by:** completes [one DEM cache key](#2026-08-26--the-dem-cache-key-has-exactly-one-definition).
- **Source:** decisions.md 2026-08-30 entry.

### 2026-08-27 — Rasterize at the pre-projection size, project once
- **Decision:** `/api/terrain/dem` reports `source_dimensions` (grid size before projection). Any layer that must line up with the DEM rasterizes at that size and lets the server project exactly once. The projected size is an output, never an input.
- **Why:** passing the already-projected width to the city raster applied the cosine factor twice (600 → 463 → 357 at Breckenridge): narrower and sheared.
- **Also:** the composite accumulator refuses a channel whose shape differs instead of reading past it (`+= weight * undefined` had turned the rest of the array into NaN).
- **Supersedes / superseded by:** refined by [projections-raster.md, 2026-10-13 — Longest side after projection](projections-raster.md): the sampling size is now derived from `dim` so the projected grid's longest side is `dim`.
- **Source:** decisions.md 2026-08-27 entry.

### 2026-08-27 — A source is available only if it has data, and an empty DEM is never cached
- **Decision:**
  - `/api/terrain/sources` computes availability from the tile count, never asserts it; the browser's select-reset rule then picks a working source.
  - An empty DEM is a failure, not a result, and is not written to the disk cache.
  - The tile-folder picker runs server-side (`tkinter.filedialog`); headless servers return 501 and the typed-path field is the fallback.
- **Why:** the missing-tile path returns zeros under HTTP 200, so a hard-coded `available: True` turned a broken config into a silent flat map; once cached, fixing the folder or adding a key appeared to change nothing. A browser cannot report an absolute path (`webkitdirectory` gives relative names), and `ocean_root` stores an absolute one.
- **Rejected:** a static source reorder; an in-page folder picker.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-27 entry.

### 2026-08-26 — The 11.9 s DEM load was two one-line bugs, not the cache design
- **Decision:** profile before redesigning. Fixes:
  - `geo2stl/dem_h5.py` resolves the SRTM HDF5 path with the same project-relative fallback as `map2stl/app/server/config.py` (geo2stl may not import `app`, so the two must be kept in step by hand).
  - The raw OpenTopography GeoTIFF cache key (`map2stl/geo2stl/opentopo.py::fetch_opentopo_dem`) no longer includes `dim`, which never reaches the API.
- **Why:** `h5_srtm_available: true` was advertised while every request fell back to the network: 11.9 s → 0.27 s. Every resolution change re-downloaded a byte-identical file. Old `opentopo/*.tif` entries are orphaned (cache was 6.9 GB; a sweep is worth scheduling).
- **Rejected:** a resolution-ladder cache with resampling — dropped once the real causes were measured.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-26 entry.

### 2026-08-26 — The DEM cache key has exactly one definition
- **Decision:** `map2stl/app/server/core/dem/dem_cache.py::dem_cache_key` (with `normalize_dem_settings`) is called by both the terrain router (writer) and `map2stl/app/server/core/export/export_params.py::resolve_dem` (reader).
  - Excluded from the key: `projection` and `clip_valid_region` — applied per request after the read, so the raw grid is cached once per bbox and toggling projection is free.
  - `DEM_CACHE_SCHEMA_VERSION` is bumped only when the meaning of a cached entry changes.
  - Client: `loadDEM()` snapshots the settings it requested into `appState.lastDemRequest`; `_demSettings()` sends that snapshot at export.
- **Why:** the hand-built reader key had drifted twice. Re-reading the form at export was a third way to miss (`highRes` overrides `dim`; controls can change between load and export). Verified: "DEM resolved from cache for export (key 0cbc4cdc, 599x600)".
- **Supersedes / superseded by:** supersedes the key-drift part of [client-orchestrated pipeline](architecture.md#2026-08-26--the-saved-location-render-pipeline-is-client-orchestrated-superseded); refined by F-DEMID (2026-09-27): `/api/terrain/dem` returns a `dem_id` (`map2stl/app/server/core/dem/dem_store.py`) that every export sends, with the settings key as fallback.
- **Source:** decisions.md 2026-08-26 entry.

### 2026-07-18 — An empty DEM is flagged, not silent, and the server can report its own state
- **Decision:**
  - A failed local fetch still returns a usable array but tags the response `dem_empty` + `dem_warning` (`map2stl/app/server/routers/_terrain/_common.py::_dem_empty_warning`); the client shows a toast linking to the Keys modal.
  - `map2stl/app/server/core/export/export.py::generate_mesh_preview` distinguishes "no DEM cached" from "DEM is flat / no elevation data".
  - `GET /api/diagnostics` (`map2stl/app/server/routers/diagnostics.py`) plus a header button shows keys, sources, cache size and a coverage probe.
  - Saving the OpenTopography key (`map2stl/app/server/routers/auth.py::save_opentopo_key`) applies without a restart; the cache dir honours `MAP2STL_CACHE`.
  - The orphaned, throwing `generateModelFromTab` was deleted.
- **Why:** a region outside local coverage (Europa) loaded an all-zeros DEM and export failed with a generic 400.
- **Supersedes / superseded by:** —
- **Source:** [FIX-dem-coverage-diagnostics](../plans/done/FIX-dem-coverage-diagnostics.md).

### 2026-12-23 — Spain's lidar ground model is a DEM source, and a region's default source is the best one covering its whole box
- **Decision:**
  - DEM source `IDEE_MDT` (`geo2stl/idee_mdt.py`): the free IDEE INSPIRE WCS ground model, 5 m
    up to ~20 km boxes, then 25 m / 200 m (server cap 4096 px a side). Whole metres are smoothed
    within ±0.5 m. A box outside Spain, or reading 0 m almost everywhere, is refused.
  - The default for a region (`geo2stl/dem_sources.py::default_dem_source` with the box,
    `GET /api/settings/default?north&south&east&west`, asked by
    `presets.js::loadAndApplyRegionSettings`) is the finest regional ground model whose data
    covers the *whole* box (`REGIONAL_SOURCES`, `covers_whole_box`), else the old rule (SRTMGL1
    with an OpenTopography key, else the local stores).
  - Only where it shows in the print: the global models' typical error, 9 m (p90 against
    lidar ground over 14 Spanish towns), at the region's vertical scale (model height, default
    30 mm, over the box's relief from a ~100-cell request) must exceed one 0.2 mm layer
    (`GLOBAL_ERROR_M`, `PRINT_LAYER_MM`). At 30 mm that is relief under 1350 m. Saved regions:
    Granada and Barcelona Eixample qualify; Sierra Nevada (2221 m relief, 0.12 mm) does not.
    If the relief cannot be read, the regional model is used.
  - First version (same day, a622510) gated on pixel size (finer than SRTM's 30 m). Replaced:
    the global error hardly falls with coarser pixels (Madrid p90 9.2 m at 5 m pixels, 7.8 m at
    120 m) because it comes from building and tree tops, not resolution; a perfect 30 m grid
    loses only 0.2-4 m (user 2026-12-23: "only use the finer meshes if it adds value at the
    resolution of the region"; measurements in plans/README.md).
  - "Whole box" = no more than 0.2 % of it on another country's land (Natural Earth 10 m
    countries, `geo2stl/borders.py::land_share_by_country`); sea is fine. Without the borders
    file the default stays global.
  - A region's saved `dem_source` still wins; the Fetch tab's sampling hint names the finer
    source when one covers the box (same rule).
- **Why:** user 2026-12-23, "Make it the default for spanish regions, make the best model
  available the default for all regions". On the Granada Alhambra cut, terrain vs lidar went
  from a median 3.2 m (p90 9.5 m) on SRTM to 0.5 m (p90 1.8 m); SRTM filled the hill's ravines by
  up to 20 m. The survey reads 0 m outside Spain, so a centre-only test would have printed
  Portugal flat on the saved "Iberia" region and the Rock flat on "Gibraltar".
- **Rejected:**
  - Box-centre coverage test: Iberia, Spain and Gibraltar boxes would default to it.
  - Rewriting saved regions' `dem_source` (Granada stores SRTMGL1): a saved value may be a
    deliberate choice; the hint offers the switch instead.
  - COP30 as the global default: unmeasured here (a DSM, buildings and canopy included); the
    global choice stays SRTMGL1 until scored against lidar ground.
- **Supersedes / superseded by:** the SRTMGL1-with-key default (still the fallback).
- **Source:** issues.md "SRTM terrain on the Alhambra hill"; comparison renders in
  `Code/claude/renders/2026-12-23-alhambra-lidar-vs-model/`.

### 2026-12-25 — Copernicus DEM from AWS is a keyless global source and the default without an OpenTopography key
- **Decision:**
  - New source `COP_AWS` (`geo2stl/copernicus_aws.py::fetch_copernicus_aws`): Copernicus GLO-30 / GLO-90
    Cloud-Optimized GeoTIFFs read straight from AWS Open Data, no key. One 1-degree tile per cell; an
    unpublished tile (HEAD 404/403) is open sea and reads 0. The 90 m bucket is used when the output
    cell is 90 m or coarser or the box exceeds 450,000 km2; reads are resampled into the output grid
    (average when shrinking, so GDAL uses the overviews). Results are cached under
    `<cache>/copernicus_aws/`.
  - No area cap of OpenTopography's (that 4,050,000 km2 is its API's limit): a cap of `MAX_TILES`
    one-degree tiles only stops continent-sized boxes; above it `geo2stl/dem.py::_fetch_copernicus_aws`
    falls back to the local tile store, else SRTM15Plus.
  - `geo2stl/dem_sources.py::default_dem_source`: regional lidar, then SRTMGL1 with a key, then `COP_AWS`
    (replaces `h5_local` / `local` as the no-key default; both stay selectable).
- **Why:** user 2026-12-25 ("Yes" to adding it and making it the no-key default). Without a key the
  app had no global DEM: the local SRTM3 store holds 94 tiles, and the source picker fell back to the
  Spain-only IDEE model, so a new region outside Spain failed with a 400 (seen on a cold audit of
  Torres del Paine). Measured: Cartagena coast 6.7 s cold, Colombia (20 x 20 degrees, 400 tiles)
  86 s cold, both ~0 s warm; a keyless click-through of Torres del Paine opened in 21 s.
- **Rejected:** keeping the 4.05 M km2 cap (copied from OpenTopography; Colombia's saved box is
  4.9 M km2 and reads fine); routing the existing `COP30` / `COP90` ids to AWS when no key (one id,
  two providers, and the OpenTopography variants keep their own cache).
- **Supersedes / superseded by:** the no-key default of `h5_local` / `local` in the 2026-12-23 entry.

## 2026-12-26 — DEM source defaults and failures are decided by the server, and never silently
- **Decision:** an absent `dem_source` means `geo2stl.dem.default_dem_source` everywhere (route,
  export cache key via `app/server/core/dem/dem_cache.py::default_source`, client, session); an unknown one is a 400. The client no
  longer falls back to `"local"` (`modules/dem/dem-source.js::selectedDemSource`).
- **Copernicus failure modes:** a tile GLO-30 withholds (Armenia, Azerbaijan; S3 answers 404) is read from GLO-90 instead of
  coming back flat (`copernicus_aws.py::_read_tile`, `CACHE_VERSION` 2); only 404 means sea, 403 and 5xx raise; an all-sea
  or fallback grid is never written to disk; a box over `MAX_TILES` raises `TooManyTiles` and the route says which source
  was used instead (`dem.py::copernicus_fallback_note`). `dem_sampling` reports 3 arcsec for the 90 m bucket.
- **Also:** region create/update refuses east <= west (antimeridian; every fetch already refused it); the cache prune
  covers `copernicus_aws`, `idee_mdt`, `shared_base`; diagnostics lists every DEM source; a missing mesh library is an
  empty list, not a 404.
- **Why:** found by the 2026-12-26 workflow battery (live AWS probe of 8 edge boxes; coverage survey). The user asked
  to "run a battery of tests to confirm all workflow paths and assumptions, and improve".
- **Rejected:** treating 403 as sea (S3 answers 404 for a missing public object; 403 is throttling or auth and must not be
  cached as flat ground).

## 2026-12-31 — DEM handles persist; cache cleanup runs only when asked
- **Decision:** `app/server/core/dem/dem_store.py::DemStore` writes each `dem_id` grid, bbox and metadata through to the `dem_handle` cache namespace (7-day TTL, not subject to the per-namespace entry cap, skipped by `clear_bbox_cache`) and reads it back after a restart; the spill folder and `purge_spill_dir` are gone. Startup pruning runs only with `MAP2STL_CACHE_PRUNE=1`; `POST /api/cache/prune` defaults to a dry run.
- **Why:** the old spill purge deleted a second server's live handles, and an export after a restart lost its bbox (HTTP 410). One implicit startup deletion was the cause of both. Plans: F-DEMSTORE, F-CACHEPRUNE.
- **Rejected:** a second store beside the cache (two TTL policies, two clear paths).

## 2026-12-31 — One registry for DEM sources; a removed source never silently becomes `local`
- **Decision:** `geo2stl/dem_registry.py::DEM_SOURCES` is the one list of elevation sources (adapters in `geo2stl/dem_adapters/`). The fetch, the default choice, `/api/terrain/sources`, `/api/diagnostics`, the `/api/terrain/dem` validation and the session's `valid_dem_sources()` read it; `DEM_SOURCE_INFO` and `REGIONAL_SOURCES` are gone. An unknown id raises `UnknownDemSource` (400 at the route). A saved region holding a removed id opens with the default source and a note naming the old id; the stored value stays until the user saves.
- **Why:** three hand-written source lists drifted (labels, ids, availability) and an unknown id quietly rendered GEBCO. Plan: F-DEMSOURCES.
- **Changed on the wire:** `/api/terrain/sources` labels now come from the adapters (e.g. "Local tile store (GEBCO 2025)"); diagnostics `dem_sources` has one entry per source id (the single `opentopo` entry became one per dataset).
