# Locator: photo-label tool (`tools/photo_label/`)

Scope: the local hand-pairing and photo-registration tool (photo point to map or Google 3D
point, camera solve) and its "our model over Google 3D" overlay. Skyline heights themselves
are in [skyline.md](skyline.md); the export pipeline the overlay reuses is in
[mesh-pipeline.md](mesh-pipeline.md) and [city2stl.md](city2stl.md).

Run: `~/.venvs/map2stl/Scripts/python.exe tools/photo_label/server.py [--port 8767] [--region granada] [--osm <path>] [--dem <tif>] [--photos <dir>]`
(the flags override the default region's entry in `regions.json`),
then open `http://localhost:<port>/`. Endpoint list: the module docstring of `server.py`.

- **Where the logic lives (F-UNIFY Phase 3, TM merge 2026-11-21):** the package `photo_label/`
  (module list under "Server, routes, config" below; `auto_pose.py`, `register.py`, `register_model.py`,
  `orient.py`, `roofwall.py`, `mask_heights.py`, `model_glb.py` too), the camera maths in
  `skyline/camera_solver.py`, `photo_view.py` and `pano_camera.py`. `tools/photo_label/server.py`
  keeps the HTTP layer and binds the package functions as `api_solve`, `api_project`, `api_get_labels`,
  `api_save_labels`, `api_photo_flag`, `api_register_candidates`, `api_register_step`, `api_depth*`,
  `api_photos_screen*`, `api_model_info`; `tiles.py` is the 3D tile client and cache.
  `tools/photo_label/terrain_solve.py` (camera_solver + photo_view) is a
  compatibility shim (the `auto_pose.py` shim was deleted by F-PHOTOLABEL). Below, `server.py::X` for a moved name means the package module that defines it,
  and `terrain_solve.py::X` means `camera_solver.py` (solve) or `photo_view.py` (projection).

- **Regions (one server, several regions):** `tools/photo_label/regions.json` (label, osm, dem, photos
  key -> folder, optional view {lat, lon, ground_m}); `regions.py::Regions` (lazy `Config` per region,
  shared key and tile session, `get`, `listing`, `tiles`), `load_regions`, `build_regions` (CLI
  overrides), `UnknownRegion` (400). Region-specific GETs take `?region=`, POSTs `"region"`; an empty
  photo key adds no path prefix (Granada labels keep their names). Multi-root photos:
  `_photo_files`, `photo_rel`, `list_photos`, `safe_photo`. Page: `tools/photo_label/static/photos.js::switchRegion`,
  `clearRegion`, `api`, `postJson`, `homeMap`, `centre3d`, `disposeModel`; region kept in `#region=<id>`.
- **Saved camera:** `api_save_labels` stores `camera` + `camera_source` in the label file; page
  `saveLabels` (also after Solve / Auto register), restore in `tools/photo_label/static/photos.js::loadPhoto`.
- **Map lines toggle** (fov wedge, sight ray per pair, cyan auto rays, buildings in view recoloured
  to match the photo): `tools/photo_label/static/map2d.js::drawMapLines`, `fpBase`, checkbox `rayChk`.
- **Buildings projected onto the photo:** `skyline/photo_view.py::project_buildings` (`MAX_VISIBLE`
  nearest in view, `MIN_DIST_M`, `MIN_VISIBLE_PX`; strip cameras through `cyl_polys`, `wrap_deg`).
- **Mask heights (auto-correct loop, plan F):** `photo_label/mask_heights.py` - per frame `analyse_frame` (`pose_gate` bad_pose check, `column_top` mask top edge, `classify` ok / too_short / too_tall, `assign_blobs` (F-MASKFIT: tower-class footprints shifted at most 6 deg onto one SegFormer blob, `linear_sum_assignment`, shared blob keeps both unshifted; unclaimed tall blob -> `missing_tower`, reported only), depth splits blobs (`load_depth`, needs `<stem>_depth.npy`); depth stop in `column_top` + `depth_base` drop opt-in (`analyse_frame(depth_stop=True)`), `unmatched_blobs`, `column_height` elevation angle x `ray_ring_dist`); across frames `aggregate` / `agree_group` (2+ views within ln 1.25), `find_reassignments`; output `to_readings` (method `photo_mask`), `merge_production` (backup + merge), `score`, `google3d_yardstick` (TODO). Runner `claude/scripts/run_mask_heights.py` (`--out DIR`, `--depth-stop`, passes depth, writes `missing_tower`, `height_mode`, `depth_stop`); tests `tests/test_photo_label/test_photo_label_mask_heights.py`.
- **Server, routes, config:** `tools/photo_label/server.py` — `LabelHandler.do_GET` / `do_POST`
  (route table; errors map `paths.py::BadRequest` / `NotFound` / `Conflict` to 400 / 404 / 409, `require_photo` checks a body's photo), `make_server`, `main`, `json_safe` (every JSON reply: NaN and infinity become
  `null`, because the browser's JSON parser rejects bare `NaN`). It binds the package functions as its
  `api_*` routes (`api_solve` = `solve.solve`, ...) and re-exports the names `claude/scripts` import;
  `tools/photo_label/tiles.py` is the Google tile client and cache. The work lives in
  `photo_label/` (split 2026-11-01, moved into the package 2026-11-21):
  `paths.py` (photo and side-file paths: `photo_files`, `photo_rel`, `safe_photo`, `label_path`, `depth_path`, `flags_path`, `image_size`; `ANNOTATIONS`, `REGIONS_FILE`),
  `footprints.py` (`overpass_to_geojson` with building multipolygon relations stitched by `_stitch_rings`,
  ids `r<relation>`; `geojson_footprints`, `name_at`, `tag_sources`, `load_heights`, `apply_heights`),
  `regions.py` (`Config`: paths, cached DEM and footprints, model build state, screen and depth job
  state; `Config.glb_path`; `Regions`, `load_regions`, `build_regions`), `photos.py` (`list_photos`, flags, `photo_flag`, `get_labels`, `save_labels`, `get_skyline`),
  `seeds.py` (`pano_seed`, `photo_hints`, `PANO_CAM_HEIGHT_M` — the server's copy is the source; `static/registration.js` mirrors it),
  `solve.py` (`solve`, `project`, `register_candidates`, `register_step`, `start_view`:
  the region's `view`, else the DEM centre), `screening.py` (`photos_screen`, `photos_screen_state`),
  `depth.py` (`depth_info`, `depth_compute`, `depth_fit`, `depth_orient`), `modelapi.py` (`model_info`),
  `latlon.py` (`dist_m`, `bearing_deg`, flat-earth).
- **Per-building heights (plan F-PHOTOPANO step 6):** a region's `heights` key in `regions.json`
  (Cartagena: `runs/cartagena/03_seeds`) -> `regions.py::Config.heights_path`; `load_heights` reads every
  `seed_*/heights.json` (`height_m` = measured, `published_m`, `tier`, `name`, `lat`, `lon`; one entry per
  building, medians over seeds), `apply_heights` merges them onto the footprints by point-in-polygon
  (seed names `b0564` do not index the pipeline footprints; else nearest bounding box within 12 m) in
  `Config.footprints`. Footprint props: `height` (drawn: OSM tag, then published, then OSM levels, else none
  -> `photo_view.building_height` 9 m), `height_source` (`osm_tag` / `osm_levels` / `published` /
  `measured_withheld` / `default`), `tier`, `measured_m` / `published_m` when they differ from the drawn
  height. `measured_withheld`: measured >= `WITHHELD_RATIO` (1.5) x published and `WITHHELD_MIN_M` (10 m)
  above it. `photo_view.py::project_buildings` returns the source and figures per building, a dashed
  `measured_outline` for withheld ones (occlusion-tested against the id buffer: nearer buildings cut it), and with `measured=True` (`/api/project` `heights: "measured"`,
  `drawn_height`) draws them at the measured height. Page: `tools/photo_label/static/map2d.js::heightText`, `fpTip`,
  `drawMeasuredOutlines`, the `#hModeSel` Heights select. Satellite readings
  (`runs/satellite/<region>/readings.json`) are not read yet (no file exists). Tests:
  `tests/test_photo_label/test_photo_label_server.py::test_heights_merge_priority_and_withheld`,
  `test_heights_nearest_footprint_and_seed_median`, `test_region_heights_reach_served_footprints`,
  `test_project_buildings_outlines_withheld_at_measured_height`.
- **Camera solve from pairs:** `photo_label/solve.py::solve` (column-only
  `skyline/camera_solver.py::solve_pose`, then the terrain fit
  `camera_solver.py::solve_terrain` with `label_priors`, `is_named`; strip cameras
  `skyline/pano_camera.py::PanoCamera`; labels off the DEM are dropped and refit), `solve.py::project`
  (`photo_view.py::project_buildings`, `building_height`, `drawn_height`). `tools/photo_label/terrain_solve.py`
  is a re-export shim.
- **Google 3D tiles proxy (key stays on the server):** `server.py::LabelHandler._proxy_tiles`,
  `tiles_upstream_url`, `rewrite_tile_uris`, `load_api_key`. Do not change without reason: the
  key must never reach the browser. Speed (a view is ~1,000 tile requests): upstream keep-alive
  pool `pooled_urlopen` / `_PooledResponse` (`_idle`), local HTTP/1.1 keep-alive
  (`LabelHandler.protocol_version`), and a `[::1]` listener `loopback_v6` so `localhost` does not
  wait ~300 ms per connection for the IPv4 fallback.
- **Auto registration against Google 3D renders:** `photo_label/register.py` — `match`
  (SIFT), `lift` (render depth to lat/lon/h), `estimate_geoid` (low percentile of mesh minus
  DEM), `solve_pose` (= `camera_solver.py::solve_pnp`, the PnP over 3D points), `register_step`; routes `solve.py::register_candidates`,
  `register_step` (server `api_register_candidates`, `api_register_step`); page side `tools/photo_label/static/registration.js::autoRegister`, `renderAt`, `settleTiles`.
  When the start guess scores below `SWEEP_IF_BELOW` inliers, `tools/photo_label/static/registration.js::sweepHeadings` renders
  `SWEEP_HEADINGS` headings at `SWEEP_HFOV`, then narrows to `SWEEP_FOVS`, and iterates from the best.
  Renders are serialised by `renderLock` (`renderAt` queues, `renderNow` renders); the offscreen viewer
  `ces.rv` is kept across photos and disposed only in `clearRegion`. The 35 mm focal length from EXIF
  (`seeds.py::photo_focal_35mm`) narrows the f range in `api_register_candidates`.
- **Start-pose guesses (preloaded, shown on the map):** `solve.py::register_candidates` seeds the
  search with request viewpoints, the title viewpoint, photo GPS (as a viewpoint, never trusted alone)
  and footprint viewpoints; `photo_hints` (credit.json title vs region `landmarks` in `regions.json`,
  "from/desde X" = viewpoint, other match = subject, `latlon.py::bearing_deg`), `tag_candidates` (source/label),
  heading re-rank toward the subject, the title viewpoint searched alone and pinned first, cache `<stem>_guesses.json`. Street View frames take their known
  pose instead: `pano_seed` (metadata.json, heading from the file name + median `heading_offset_deg`,
  the file's real size). Panorama-pipeline frames (`runs/<region>/03_seeds/seed_<id>/` with views.json +
  pose.json; Granada `panoview` frames via `manifest.json`; roots `seeds` / `panoview` in `regions.json`)
  take `pano_seed`'s other branches (`_seed_frame_pose`, `_panoview_pose`): source `pano_anchor`, `elev_fitted`
  when pose.json has `cam_elev_m` (drone); the page treats it like `pano` (`tools/photo_label/static/registration.js::isPanoStart`: no heading
  sweep, mesh-ground height unless `elev_fitted`); `_photo_files` hides mask/seg files (`_is_seed_nonframe`) but lists the strip `pano.png`,
  `fillPhotoSel` groups seed frames in an optgroup per folder. Page: `tools/photo_label/static/guesses.js::loadGuesses`, `applyGuess`, `drawGuesses`, `searchHere`
  (drag), `clearGuesses`, checkbox `guessChk`.
- **Flag a bad photo:** `POST /api/photo/flag` (`<annotations>/<region>_photo_flags.json`), hidden by
  `list_photos` (`?all=1` lists them with `bad`), `photos.py::photo_flag`, `_set_flag`, `flags_path`; page `tools/photo_label/static/photos.js::flagPhoto`, button `flagBtn` with Undo; checkbox `flagChk` "Show flagged" lists them marked ⚑
  (`loadPhotoList` with `?all=1`, `fillPhotoSel`, `photoOpt`, `syncFlagBtn`: the button becomes Unflag).
- **Pano strip as a photo (`03_seeds/seed_N/pano.png`, 2688x540):** `skyline/pano_camera.py::PanoCamera`
  (cylindrical camera, same `project_ll` / `project_dirs` / `backproject` as `PinholeCamera`, `cylindrical = True`;
  heading = col0 + col*deg_per_col, col0 180 so north is mid-strip; row = horizon_row - f tan(elev)),
  `load_seed_camera` (pano.json + pose.json; `weak` for pose_branch `overhead`, seed 6),
  `fit_col0_heading` (re-fits col0 from the 12 frames by template match; Cartagena seeds 1/4/5/6 give 179.87 /
  179.78 / 180.15 / 180.07), `seed_frame_cameras` (views.json -> pinhole dicts), `strip_to_pinhole` /
  `pinhole_to_strip` / `pinhole_dirs`. Server: `paths.py::is_seed_strip`, `_seed_strip_pose` (via `pano_seed`;
  listing adds `projection: "pano_cylindrical"`), `build_camera`, `_solve_pano` (`api_solve` with
  `camera.projection`), strip branch of `api_register_step` (`body["strip"]`: resample strip to the frame, run
  `register.register_step`, map pairs back to strip px). `photo_view.py::project_buildings` / `cyl_polys` /
  `_solve(pano=True)` accept either camera. Page: `tools/photo_label/static/draw.js::layoutWide` (body.widePhoto), `autoRegisterStrip`.
- **Photo order, hidden seed frames (2026-11-15):** `paths.py::photo_files` sorts by the order of
  `cfg.photo_roots` (`regions.json`: Cartagena lists `seeds` before `commons`), then folder (natural order,
  `_natural`), then the strip (`is_seed_strip`) first in its folder. A root nested inside another (Granada `commons` = `runs/photo/commons/granada`, 369 Commons originals with a `manifest.json` of author / licence, inside the `""` root `runs/photo`) is listed only under its own key, and `_DERIVED` hides `_roofwall` side files (`tests/test_photo_label/test_photo_label_pano_seeds.py::test_listing_nested_root_and_roofwall`). `photos.py::list_photos` leaves out the
  single frames of a seed folder that has a `pano.png` (`paths.py::_is_seed_frame`); `_photo_files`,
  `seeds.py::pano_seed`, `screening.py` and `register_model.py` still use them, and `safe_photo` opens them by
  path. Page: `static/photos.js::fillPhotoSel` (optgroup per `seed_N` folder), `switchRegion` / `onFlagChk` open
  list[0] = the first strip. Tests: `tests/test_photo_label/test_photo_label_skyline.py::test_order_follows_roots_and_strip_first`,
  `test_frames_hidden_from_list_only`.
- **Skyline pairs on a seed strip (read-only, never saved):** `seeds.py::skyline_pairs` reads the report named by
  the seed's `pano.json` (`report`, else first folder of `source`; `seeds.py::_skyline_report`, under
  `paths.py::SKYLINE_REPORTS`), takes views `seed_N_<bearing>` of `heights.json` schema 3, and projects DEM ground
  at the centroid + the view's `height_m` through `pano_camera.load_seed_camera` (col0 180: report strips are
  rolled so north is mid-strip; verified, see test and `fit_col0_heading` 180.0 on seeds 1/4/5/6). Row = auto-pair
  label row + `source: "skyline"`, `confidence`, `tier`, `feature_id`. Route `GET /api/skyline?photo=`
  (`photos.py::get_skyline`); page `static/photos.js::openPhoto` puts them in `st.auto` (cyan). Never saved:
  `static/labels.js::payload` filters `source "skyline"`, `photos.py::save_labels` drops them and
  `api_get_labels` hides any in an old file. Solve does use them: `registration.js::solveNow` and the strip
  solve send `payload(withAuto, true)` (forSolve), which appends the skyline rows to the solve request only, each with the report's `height_m`. `camera_solver.py::solve_terrain_once` holds a label's `height_m` fixed instead of fitting it (free heights let the projected pairs fit at 0 px while the pose drifted). Tests: `test_skyline_pairs_project_the_top`, `test_save_drops_skyline_rows`, `tests/test_photo_label/test_photo_label_server.py::test_fixed_label_heights_pin_the_camera`.
- **Auto screening (street-level frames, stitched panoramas):** `photo_label/screen.py` —
  `screen_from_labels` (rules: ground share >= `GROUND_MAX`, aspect >= `PANORAMA_ASPECT`),
  `geometry_reason` (known pose: camera under 5 m above ground, nearest building under 50 m;
  `measure_pose` via `photo_view.py::project_buildings(min_dist_m=)`), `screen_photo`
  (cache `<stem>_screen.json`, SegFormer only when no earlier rule fired; a known pose
  (`screening.py::_pose_geometry`) skips only the aspect rule); calibration
  `claude/scripts/screen_metrics.py` -> `runs/screen_metrics.json`; job
  `screening.py::photos_screen` / `screen_region` / `_screen_flag` (GET state `api_photos_screen_state`,
  flags through `_set_flag`; no CUDA and > `SCREEN_CPU_MAX` photos = aspect only); page `tools/photo_label/static/screening.js::screenPhotos`
  (polls from `switchRegion`, Undo unflags).
- **Footprints speed:** server `Config.footprints_bytes` (serialised once, 6 decimals, gzip); page
  draws on one canvas `fpRenderer` and keeps only those near the view on the map, `fpWindow`
  (`fp.all` in `static/map2d.js`, `FP_MIN_ZOOM`).
- **Geoid:** a region's measured `geoid_m` in `regions.json` (`Config.geoid_m`, `solve.py::start_geoid`)
  is used as is (`register_step(fit_geoid=False)`); without one, `register.py::geoid_from_render` (every
  depth cell) and `autoRegister` re-renders once when the measured geoid moves > 3 m.
- **Pano camera height:** `tools/photo_label/static/registration.js::meshGround` (lowest Google mesh point within 8 m) + `PANO_CAM_HEIGHT_M`,
  applied in `autoRegister` to a `pano` start.
- **Start pose without pairs (skyline vs DEM horizon):** `photo_label/auto_pose.py` —
  `candidate_poses`, `photo_skyline`, `dem_horizon`, `horizon_rows`.
- **Our city model over Google 3D** (opacity, Model/Google/Both, dz nudge, live geoid):
  `photo_label/model_glb.py` — `build_or_load` (cache `runs/photo_label_model/<region>_<key>.glb`
  + `.json`), `choose_inputs` / `find_city_payload` (app OSM cache payload overlapping the DEM
  most, read only; else `footprint_layers`), `resample_dem`, `build_model`
  (`city2stl/citymodel/on_terrain.py::build_city_model`, true scale, `cache=False`), inversion
  `model_to_lonlath` / `model_to_enu`, geodesy `lonlath_to_enu` / `enu_rotation`, glb writer
  `model_glb`, geoid sample points `ground_samples`. Routes `modelapi.py::model_info`,
  `_build_model`, `GET /api/model.glb`. Page: `tools/photo_label/static/model.js::loadModel`, `modelMatrix`,
  `modelShader`, `measureGeoid`, `applyModelShow`.
- **Depth view (server half) and tile cache:** `depth.py::depth_info` (GET, `<stem>_depth.npy`, `_block_mean`),
  `api_depth_compute` / `_compute_depth` (GPU thread, `Config.depth_state`), `api_depth_fit` (metres = a / (disp - b));
  Google tile disk cache `tile_cache_get`, `tile_cache_put`, `tile_cache_trim`, `_max_age`, `TILES_CACHE_DIR`
  (`runs/photo_label_tiles`, 2 GB cap), used by `LabelHandler._proxy_tiles`. Tests: `tests/test_photo_label/test_photo_label_depth.py`.
- **Page:** `tools/photo_label/index.html` (markup) plus ES modules in `tools/photo_label/static/`, served
  by `server.py` at `/static/<file>` (`.js`/`.css` only). `main.js` boots and wires events; shared state in
  `state.js` (`st`, `dv`, `app`, `fp`, `ces`, `mdl`). 2D map `labels.js::mapClick`, `map2d.js::setMapMarker`;
  3D `cesium3d.js::initCesium`, `setMode3d`, `pick3d`, `groundUnder`, `viewFromCamera`; photo canvas
  `draw.js::draw`, `drawBuildings`; pairs `labels.js::renderRows`, `select`, `removePair`, autosave
  `labels.js::scheduleSave` (500 ms debounce, header state `chrome.js::setSaved`).
  Smaller helpers: `state.js` `DV_TABS`, `TOOL_KEYS`, `ui`, `toolOn`, `app.solveBusy`; `api.js::getJson`;
  `chrome.js::fmt` (null-safe number for result lines); `cesium3d.js::lookFrom`, `applyFov`, `syncCesMarkers`;
  `registration.js::onSolve`, `labels.js::syncSolveBtn`, `ensureRenderViewer`, `disposeRenderViewer`; `labels.js::flushSave`;
  `photos.js::onFlagChk`, `onFlagBtn`; `depth-view.js::depthHover`, `computeDepth`, `dvReset`; `orient.js::orFill`;
  `geo.js::pinholeProject`, `cesiumView`, `cesiumBasis`; `strip.js::STRIP_PAIRS_PER_FRAME`.
  Stale-result guards: async handlers compare `app.regionSeq` and the open photo after every await.
- **Beginner mode and Settings:** `static/ui.js` — `setMode` (Beginner / Custom / Everything), `setTool`
  (elements marked `data-need="<tool>"`), `setAutoScreen` (region load screens only when on, default on),
  `applyUi`, `openSheet`; persisted with `util.js::prefSet`. Design: `docs/design-guidelines.md`; mockups
  `Code/claude/mockups/2026-11-01-photo-label/`.
- **Orientation (roof / wall / ground, wall facing, roof pitch, per building):** `photo_label/orient.py` —
  `camera_axes`, `backproject`, `normals`, `classify`, `building_summary`, `rasterize`; route
  `depth.py::depth_orient` (`_orient_source`, `_orient_ground`, side file `<stem>_orient.json`).
  Photo-depth scale: a/b from the body (Google fit), else the a/b saved in `<stem>_orient.json`, else
  `depth.py::_fit_from_buildings` (median disparity per projected building against its distance); reply `fit_source`.
  So the tab works without rendering Google depth. Tests: `tests/test_photo_label/test_photo_label_orient.py::test_route_reuses_saved_fit`,
  `test_route_fits_photo_depth_to_building_distances`.
  Page tab `or`: `tools/photo_label/static/orient.js::dvOrient`, `orHolder` (result on the Google entry, else on `dv.p`),
  `orDecode`, `orRgb`, `orSet`, `orMarks`, `orHover`; "Detail: Grid / Full" (`#oDetail`, `dv.detail`) sends `full: true`.
  **Full-resolution roof / wall / ground:** `photo_label/roofwall.py` - `roofwall_mask` (reads `<stem>_depth.npy`,
  `_orient.json`, `_labels.npy`; CLI writes `<stem>_roofwall.png` + `.json`), `classify_full` (wide-stencil `orient.py::normals`
  `radius`/`step`), `vote` (per-building roof majority), `load_buildings` (region DEM + OSM, read-only), `refine` (SegFormer rules: sky / vegetation / water / vehicles = 0, non-building = ground only,
  edge gaps filled by same-group vote); route flag `depth.py::depth_orient` body `full`. Test:
  `tests/test_photo_label/test_photo_label_orient.py::test_full_res_refine_masks_sky_and_keeps_planes`.
- **Depth view (photo / photo depth / Google depth / difference / edges tabs):** page only, `tools/photo_label/static/depth-view.js::dvLayer`, `drawBase`, `dvChrome`,
  `setTab`, `dvRefresh`, `dvLoadDepth`, `dvGoogle` (via `renderAt(cam, geoid, gridW)`), `dvFit`, `photoM`, `googleM`, `edgeGrad` (Sobel of depth / depth, p98 grey ramp, cached per fit on `dv.p.edge`; the "ed" tab), `edgeAt`, `turbo`, `divRgb`;
  server calls `/api/depth`, `/api/depth/compute`, `/api/depth/fit`.
- **Register a photo against our own model (edges, no textures):** `photo_label/register_model.py` -- `refine`, `ModelScene`, `model_wireframe`, `render_depth`, `visible_samples`, `photo_features`, `evaluate`; CLI `--region R --eval-panos|--eval-labels`, overlays in `runs/photo_label_model_register/`.
- **Tests:** `tests/test_photo_label/test_photo_label_server.py`, `tests/test_photo_label/test_photo_label_regions.py`, `tests/test_photo_label/test_photo_label_register.py`,
  `tests/test_photo_label/test_photo_label_model.py`, `tests/test_photo_label/test_photo_label_auto_pose.py`, `tests/test_photo_label/test_photo_label_depth.py`,
  `tests/test_photo_label/test_photo_label_orient.py`, `tests/test_photo_label/test_photo_label_guesses.py`, `tests/test_photo_label/test_photo_label_screen.py`,
  `tests/test_photo_label/test_photo_label_pano_camera.py`, `tests/test_photo_label/test_photo_label_pano_seeds.py`,
  `tests/test_photo_label/test_photo_label_mask_heights.py`, `tests/test_photo_label/test_photo_label_register_model.py`, `tests/test_skyline/test_skyline_camera_solver.py`.

## In the app: Tools > Photo solve (F-UNIFY Phase 4 part 3)
- **Router and service:** `app/server/routers/photo.py` (routes under `/api/photo/`, list in its
  docstring), `app/server/core/registration/photo_solve.py` (imports `photo_label`, screening included:
  `screen_start` / `screen_state`; `regions`, `solve`, `project`, `footprints`, `candidates`, `save_heights`, `commons_search`,
  `commons_add`, `add_photo`). Env: `MAP2STL_PHOTO_REGIONS_FILE`, `MAP2STL_PHOTO_ANNOTATIONS_DIR`.
- **Page:** `app/client/static/js/vue/components/views/PhotoSolvePage.vue`; pure logic
  `modules/ui/photo-solve-format.js` (`stepHint`, `cameraRows`, `fovWedge`, `llToScreen`,
  `heightRows`, `labelsPayload`).
- **Google:** none. Jobs and solve run in `google_usage.cache_only()`; the Config has no key.
  The 3D tile proxy, `api_register_step`, depth and orientation, GLB overlay stay in the tool.
- **Heights sidecar:** `<annotations>/<region>_photo_heights.json`, source `photo`.
- **Tests:** `tests/test_photo_label/test_photo_solve_router.py`, `tests/js/photoSolveFormat.test.js`.
