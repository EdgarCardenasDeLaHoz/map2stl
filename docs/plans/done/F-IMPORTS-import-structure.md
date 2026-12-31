# F-IMPORTS — Enforced import structure

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user); done 2026-12-31._

_Progress 2026-12-31: steps 0, 0b, 1, 2a-2c, 3, 4, 5, 6, 7 done (batches 9a-11b); step 8 (the `# lazy:` guard) is next._

Scope: enforce the package layering with `import-linter` in pre-push and CI, end cross-package
imports of private names, classify and annotate the function-level first-party imports, and
keep `tools/` off app internals. Behaviour does not change; this plan runs after the package
moves (F-CORESPLIT, F-SKYLINEPKG, F-PHOTOLABEL, F-SPLITFILES, F-TESTLAYOUT) so it edits final paths.

## Decisions (2026-12-30, user)

- numpy2stl changes (step 3) are made in a numpy2stl worktree outside OneDrive, on a branch,
  tested there, and pushed to numpy2stl master if green; the OneDrive checkout pulls later.
- import-linter is installed into `~/.venvs/map2stl` (non-editable) when step 1 runs.
- Tools keep importing `app.paths::REPO_ROOT` (small, dependency-free).
- Contract 6 (tools must not import `app.server`) falls back to the AST test if import-linter
  cannot see `tools/` (no `__init__.py`).
- **Contract 6 is met by cutting the indirect chain, not by allowing it** (decided 2026-12-30). Tools import `app.session.terrain_session`, and two session modules reach `app.server`: `app/session/_terrain_session/_heights.py:10` imports `app.server.config` (`OPENTOPO_API_KEY`) at top level, and `_roof_ml.py:302` lazily imports `app.server.core.city.height.train` (`collect_tiles`). Step 0b fixes both before contract 6 lands; no `allow_indirect_imports`.
## Evidence

AST scan of every first-party `.py` outside `tests/` on 2026-12-30 (paths are pre-move; the
steps use the post-move names, e.g. `skyline` becomes `skyline`).

- **Upward edges (5), all scheduled for removal elsewhere:**
  `app/server/core/export/export_params.py:281` imports `app.server.routers.composite`
  (`compute_composite_dem`); `app/server/core/city/skyline_runs.py:64` imports `app.server.routers`
  (`reports`) — both fixed by F-CORESPLIT step 7. `city2stl/cadastre_towers.py:76`,
  `city2stl/height/satellite/readings.py:94` (`skyline._core.tiers`) and
  `city2stl/panorama_heights.py:197` import skyline — fixed by F-PHOTOLABEL step 4.
  No `geo2stl`/`city2stl` file imports `app`; no `geo2stl` file imports `city2stl`.
- **numpy2stl** (`../numpy2stl/src/numpy2stl`, sibling repo) imports nothing from map2stl.
  It is installed in the venv and in CI, so a contract here can cover it.
- **Hooks:** `.githooks/pre-push` runs pytest, and vitest + eslint in the background with
  `.rc` files, on a clean detached checkout with `PYTHONPATH` set; it does not run ruff.
  `.github/workflows/ci.yml` runs `ruff check .` (step "Lint") then pytest. `import-linter`
  is not installed in `~/.venvs/map2stl`.
- **Cross-package private imports:** 58 import sites, 55 names, 21 owning modules,
  19 importing files (skyline as importer excluded). By owner:

  | Owner (post-move) | Names | Importers |
  |---|---|---|
  | `city2stl.height.service` | `_select_providers` | `app/server/routers/height.py` |
  | `city2stl.height.train` | `_DEFAULT_CITIES` | `app/server/core/city/height/train.py`, `app/session/_terrain_session/_roof_ml.py` |
  | `city2stl.heights` | `_fill_heights` | `tools/eval/eval_roof_tags.py` |
  | `city2stl.registration.align_edit` | 8 helpers (`_meta`, `_load_gray`, `_fetch_sat`, …) | `tools/align_tool/server.py` (re-export block, `noqa: F401`) |
  | `city2stl.registration.consensus` | `_place`, `_rival_offset` | `tools/align_tool/auto_register.py` |
  | `city2stl.registration.osm_water` | 11 (`_overpass`, `_layer`, `_rasterize`, …) | `tools/align_tool/locate.py` (re-export block from 2026-09-27) |
  | `city2stl.roof_nets` | `_FPN`, `_build_mobilenet_backbone`, `_mobilenet_out_channels`, `_require_torch` | `tools/ml/models.py` |
  | `photo_label.{paths,screening,seeds,solve}` | 5 | `tools/photo_label/server.py` |
  | `skyline.camera_solver` | 7 (`_cam`, `_rt`, `_solve_terrain_once`, …) | `photo_label/register.py`, `tools/photo_label/terrain_solve.py` |
  | `skyline.photo_view` | 7 (`_CLAMP`, `_NUM`, `_cyl_polys`, …) | `tools/photo_label/terrain_solve.py` |
  | `skyline.{depth_estimation,_core.segmentation}` | `_depth_anything_raw`, `_ensure_label_map` | `photo_label/depth.py`, `photo_label/screen.py` |
  | `skyline.{region_data,streetview_io}` | `_load_site_seed_urls`, `_parse_streetview_url` | `app/server/core/city/skyline_runs.py` |
  | numpy2stl (4 modules) | `raster.burn::_as_geojson_pairs`, `raster.segment::_adaptive_residual_threshold`, `registration.align.metrics::_tolerant_iou`, `registration.align.transform::_decompose_matrix` | `geo2stl/hydrology.py`, `tools/align_tool/{export_align_data,locate_buildings}.py`, `city2stl/registration/align_edit.py` (2), `city2stl/registration/scripts/robustness_test.py` |

  Tests name 31 of the 55 (`grep -rlw`); `tests/test_city2stl/test_registration_street_place.py` patches
  `locate._overpass` four times. numpy2stl's own tests use none of its four.
- **Function-level first-party imports:** 761 in all; 452 outside skyline/photo_label:
  city2stl 131, `app/server/core` 104, routers 80, tools 64, geo2stl 49, `app/session` 21,
  other `app` 3. skyline (262) and photo_label (47) are out of scope here.
  Of the 452: **315 target a module already loaded by `import app.server.server`** (no startup
  saving: a cycle breaker or habit), 93 target a module not loaded at startup, 44 sit inside
  `try` (optional dependency). Top files: `city2stl/canopy.py` 18, `city_model.py` 16,
  `app/server/core/export/export.py` 16, `routers/composite.py` 15, `geo2stl/dem.py` 14,
  `core/export/export_params.py` 13, `routers/cities.py` 13.
- **Startup baseline:** `python -X importtime -c "import app.server.server"` = 5.9 s cumulative
  on this PC. torch, osmnx, ee, geopandas, sklearn, matplotlib are not loaded at startup; the
  heaviest loaded are numpy2stl 0.86 s, trimesh 0.83 s, fastapi 0.63 s, pandas 0.58 s.
- **Tools on app:** 19 files: 18 import `app.paths::REPO_ROOT`, 5 import
  `app.session.terrain_session::TerrainSession` lazily (`tools/data/harvest_roof_crops.py`,
  `tools/data/seed_eval_regions.py`, `tools/ml/data/datasets.py`, `tools/eval/eval_pseudo_ndsm.py`,
  `tools/eval/eval_roof_classifier.py`). `REPO_ROOT` only (14): `tools/align_tool/paths.py`,
  `tools/ml/{data/collect_osm_tiles,analyze_growth_degradation}.py`, 11 under
  `tools/ml/{analysis,eval,train}/`. None imports `app.server`.

## Decisions

- **Contracts** (`[tool.importlinter]` in `pyproject.toml`, `root_packages = app, city2stl,
  geo2stl, numpy2stl, skyline, photo_label, tools`):
  1. forbidden: `geo2stl`, `city2stl`, `numpy2stl`, `skyline`, `photo_label` -> `app`;
  2. layers: `app.server.routers` above `app.server.core`;
  3. forbidden: `city2stl` -> `skyline`, `photo_label`; 4. forbidden: `geo2stl` -> `city2stl`;
  5. forbidden: `numpy2stl` -> `app`, `city2stl`, `geo2stl`, `skyline`, `photo_label`
     (checked from here; layering inside numpy2stl belongs to its own repo, not this plan);
  6. forbidden: `tools` -> `app.server`, `app.client`.
  The contracts land after F-CORESPLIT 7 and F-PHOTOLABEL 4, so no `ignore_imports` entries.
- **Install path:** `"import-linter>=2.1"` in the `dev` extra; exact `==` pin in
  `requirements.txt` (the constraints file after F-DEPS). Installing into the shared venv is a
  user-approved main-thread step, non-editable: `~/.venvs/map2stl/Scripts/python -m pip install
  -c requirements.txt import-linter`. Never `pip install -e` from a worktree.
- **Private names:** rename to public at the owner; keep an alias `_old = new` **only for a name that a test or another module imports**, never for a name a test patches: an alias binds the same object under a second name, so `monkeypatch.setattr(m, "_old", fake)` would no longer affect callers of `new`. Patched names get their patches retargeted to the new public name at the owner (example: `tests/test_city2stl/test_registration_street_place.py:32,708` patch `sp.locate._overpass`; they become `city2stl.registration.osm_water.overpass`). Re-export blocks in `tools/align_tool/{server,locate}.py` go: callers
  import the owner, tests patch the owner. numpy2stl gets public names in its own repo first.
- **Lazy imports:** hoist when the trial shows no cycle and no startup cost; otherwise keep with
  `# lazy: cycle <a>|startup <dep>|optional <dep>|patched <test>`. Hoisting `from m import f` to
  module top breaks `monkeypatch.setattr(m, "f", …)`; such sites become `import m` + `m.f` or stay.
- **Tools:** `TerrainSession` is the SDK and `app.paths` a dependency-free leaf; both stay.
  Neither is moved by F-CORESPLIT, so tools need no rewrite and no ordering against it.

## Steps

One agent each. Run tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the
worktree root, never bare `pytest`, with a timeout.

0. **Install (user step, main thread).** The pip command above; record the installed version.
0b. **Cut the app.server chain from the SDK** (before step 1; runs in the same batch, first). (a) `_heights.py`: drop `from app.server.config import OPENTOPO_API_KEY`; call `geo2stl.opentopo.get_api_key()` where it is used (lines ~87 and ~89, inside the provider lambdas, so the key is read at call time). (b) `_roof_ml.py:302`: `collect_tiles` has **no library equivalent today** (checked: `city2stl.height.train` holds `TrainConfig`, `train`, `_DEFAULT_CITIES` but not `collect_tiles`, whose home is `app/server/core/city/height/train.py` and which itself imports `app.server.config`). Move `collect_tiles` into `city2stl/height/tiles.py`, replace its `from app.server.config import OPENTOPO_API_KEY` with `geo2stl.opentopo.get_api_key()`, and make `app/server/core/city/height/train.py` import it from there (its CLI `main` stays); `_roof_ml.py` imports `city2stl.height.tiles.collect_tiles`. Retarget `tests/test_city2stl/test_height/test_train.py` (`collect_tiles` mock-provider tests) to the new module. Test: a subprocess imports `app.session.terrain_session` and asserts no `app.server*` module is in `sys.modules`.
1. **Layer contracts.** Add the six contracts and the dev/pin entries. Pre-push: run
   `$HOME/.venvs/map2stl/Scripts/lint-imports.exe` from `$WT` in the background beside eslint,
   with its own `.rc`/`.log` and the `for step in vitest eslint` loop extended. CI: a "Layers"
   step after "Lint", `working-directory: map2stl`, `run: lint-imports`. Add the contract list
   to `docs/reference/packages.md`.
   Files: `pyproject.toml`, `requirements.txt`, `.githooks/pre-push`, `.github/workflows/ci.yml`,
   `docs/reference/packages.md`.
2a. **Private names, city2stl / app / tools owners.** Rows whose owner is `city2stl` (`height.service`, `height.train`, `heights`, `registration.align_edit`, `registration.consensus`, `registration.osm_water`, `roof_nets`): rename at the
   owner, update importers (`app/server/routers/height.py`, `app/server/core/city/height/train.py`, `app/session/_terrain_session/_roof_ml.py`, `tools/**`), retarget test patches (`sp.locate._overpass` ->
   `city2stl.registration.osm_water.overpass`; aliases only for imported-not-patched names, see Decisions), drop the two re-export blocks in `tools/align_tool/{server,locate}.py`. Add
   `tests/test_import_rules.py::test_no_cross_package_private_imports` (AST walk; package =
   top-level name; `ALLOWED` dict holding the numpy2stl sites and the 2b rows, shrink-only). The test is a repo-wide guard: flat in `tests/`, on [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md)'s root allow-list.
   Files: the city2stl owner modules and their importers in the table, the tests that name them, `tests/test_import_rules.py`.
2b. **Private names, skyline / photo_label owners.** Runs after 2a (sequential, same batch family, never in parallel: both edit `tests/test_import_rules.py` and `tools/photo_label/`). Rows `photo_label.{paths,screening,seeds,solve}`, `skyline.camera_solver`, `skyline.photo_view`, `skyline.{depth_estimation,_core.segmentation}`, `skyline.{region_data,streetview_io}`: rename at the owner, update importers (`photo_label/register.py`, `photo_label/depth.py`, `photo_label/screen.py`, `tools/photo_label/{server,terrain_solve}.py`, `app/server/core/city/skyline_runs.py`), retarget patches, empty its part of `ALLOWED`.
   Files: the skyline and photo_label owner modules and importers in the table, the tests that name them.
2c. **Private names, attribute-form rows and skyline importer.** After 2b. Rename at owner (public name, patches retargeted, importers updated, rows removed from `ALLOWED`): `skyline.benchmark` (`_erode`, `_polygon`), `city2stl.height.survey_fill` (`_fetch_default`), `city2stl.landmarks` (`_footprint_bbox`), `city2stl.resources` (`_gpu_lock_fd`), `skyline.seed_selection` (`_PROPOSALS_DIR`), `skyline.streetview_io` (`_default_streetview_image_size`), `skyline.photo_view` (`_num`), `geo2stl.tiles` (`_tile_files`), `geo2stl.cache` (`_array_dir`); plus `skyline/benchmark_sources.py` importing `_REGISTRY`/`_PROVIDER_MAP` from `city2stl.height.service`. Importers: `app/server/core/city/{benchmark_scores,city_data,landmarks,skyline_runs}.py`, `app/server/core/dem/tile_store.py`, `app/server/core/storage/cache.py`, `photo_label/footprints.py`.
3. **numpy2stl public names (repo `../numpy2stl`, separate commit there).** Add
   `as_geojson_pairs`, `adaptive_residual_threshold`, `tolerant_iou`, `decompose_matrix`;
   keep the private names as aliases so either PC's map2stl keeps working. Run numpy2stl's tests.
   Push before step 4 (CI checks out numpy2stl main). Files: `src/numpy2stl/raster/{burn,segment}.py`,
   `src/numpy2stl/registration/align/{metrics,transform}.py`.
4. **Switch the numpy2stl call sites.** The five importers in the table; empty `ALLOWED`.
   Files: `geo2stl/hydrology.py`, `city2stl/registration/align_edit.py`,
   `city2stl/registration/scripts/robustness_test.py`,
   `tools/align_tool/{export_align_data,locate_buildings}.py`, `tests/test_import_rules.py`.
5. **Lazy-import classifier and startup guard (no hoisting).** `scripts/audit_lazy_imports.py`:
   lists each function-level first-party import, then classifies it: `try` -> optional;
   target not loaded by `import app.server.server` and its import costs > 20 ms
   (`-X importtime`) -> startup; else hoist it in a temporary copy and import the module and
   `app.server.server` in a subprocess -> cycle on error; tests that patch the name ->
   patched; else hoist. Add `tests/test_import_rules.py::test_server_import` (subprocess:
   `import app.server.server`; fails if torch, osmnx, ee, geopandas, sklearn or matplotlib
   is in `sys.modules`, or cumulative import time > 20 s).
   Files: `scripts/audit_lazy_imports.py`, `tests/test_import_rules.py`.
6. **Apply, `app/`.** Hoist or annotate every site the script lists under `app/server/core`,
   `app/server/routers`, `app/session`, `app/*.py`. Fix a cycle only where one name moves.
   Files: the listed `app/` files (core `export*.py`, `preflight.py`, `skyline_runs.py`,
   routers `composite.py`, `cities.py`, `_terrain/hydrology.py`, session `_heights.py`, …).
7. **Apply, libraries and tools.** The same for `city2stl/` (`canopy.py`, `citymodel/`,
   `roof_imagery.py`, …), `geo2stl/` (the split `dem` modules, `water_layers.py`), `tools/`.
   Files: the listed files under `city2stl/`, `geo2stl/`, `tools/`.
8. **Lazy guard.** `tests/test_import_rules.py::test_lazy_imports_are_annotated`: every
   remaining function-level first-party import outside skyline/photo_label carries `# lazy:`.
   Files: `tests/test_import_rules.py`.

## Files touched

Listed per step. 6 and 7 are disjoint by directory, and each agent edits tests only inside its own package's test folder (6: `tests/test_server/`, `tests/test_session/`; 7: `tests/test_city2stl/`, `tests/test_geo2stl/`, `tests/test_tools/`), so the two agents cannot collide on a test file. 2a and 2b run in sequence, and 2a and 4 share `align_edit.py`, in different batches.

## Tests

- Step 1: `lint-imports` exits 0; a scratch upward import makes it fail, then is reverted. `bash -n .githooks/pre-push`.
- Steps 2a, 2b, 4: `tests/test_import_rules.py` plus every test file the renames touch.
- Step 3: numpy2stl's own suite from `../numpy2stl`.
- Steps 5–8: `tests/test_import_rules.py`, `lint-imports`, and the tests of each edited file;
  `python -c "import app.server.server"` after each.
- Main thread after each batch: full suite (`-m pytest`) and `lint-imports`.

## Risks

- **Hoisting breaks patches silently.** A test patching `m.f` stops affecting a caller that
  bound `f` at import; it may still pass against live code. The classifier's "patched" class
  exists for this; never hoist a site it marks.
- **Hoisting adds startup cost.** A site whose target is not loaded today can pull in a heavy
  dependency; the startup test catches the listed ones, the 20 s ceiling the rest.
- **Indirect imports.** Forbidden contracts check chains by default; an indirect chain the
  AST scan did not see may fail step 1. Fix the edge, do not add `allow_indirect_imports`.
- **`tools` is a namespace package** (no `__init__.py`). If grimp rejects it as a root
  package, drop contract 6 to an AST check in `tests/test_import_rules.py`.
- **numpy2stl version skew** between PCs and CI: step 3 keeps the private aliases.

## Acceptance

- `lint-imports` passes with six contracts, in pre-push and CI, with no `ignore_imports`.
- `tests/test_import_rules.py` passes: no cross-package private import (empty allowlist),
  server import within limits and without the heavy modules, every remaining lazy first-party
  import annotated.
- Full suite green; `docs/reference/packages.md` lists the contracts.
