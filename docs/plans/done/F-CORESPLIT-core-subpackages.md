# F-CORESPLIT — Group `app/server/core` into subpackages

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 6, steps 0-7; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: move the 35 flat modules of `app/server/core/` (plus `height/`) into five subpackages
by subsystem, updating every importer, test and doc pointer in the same step. Behaviour, routes
and the client contract do not change; routers stay where they are.

## Evidence

Counts from `grep` on 2026-12-30 (files that import the module, then test files among them).

- **Flat and large:** 35 modules, 0–1081 lines each; the biggest are
  `app/server/core/city_data.py` (1081), `export.py` (987), `mesh_import.py` (842),
  `city_model_task.py` (514).
- **Heaviest importers:** `cache` 36 (13 tests), `height/` 28 by name match but only
  `height/train.py::collect_tiles` is real (1 app caller, 3 test files), `city_data` 26 (16),
  `export` 17 (10), `export_params` 16 (11), `export_tasks` 16 (12), `city_model_task` 13 (10),
  `validation` 13, `jobs` 12. Most others have 1–7.
- **Cycles that exist today, all broken by function-level imports:**
  `export.py` imports `export_tasks::ExportTask` at top level, and
  `export_tasks.py::_run` imports `export::_run_export_pipeline` lazily;
  `export_tasks` imports `city_model_task::run_city_model` lazily while
  `city_model_task.py` imports `export`, `export_params`, `export_tasks`, `preflight`,
  `puzzle`, `recipe`, `landmarks`, `city_data` at top level; `preflight.py` imports
  `city_model_task` lazily.
- **`terrain_height.py` belongs with export, not DEM:** it imports `city_data`,
  `city_model_task`, `export::terrain_stage` and `export_params::ExportContext` at top level.
- **String-path monkeypatching in tests** (12 test files): `"app.server.core.city_data.…"` 24
  times, `"app.server.core.cache.…"` 15, `export_tasks` 2, `slicer`, `river_lines`, `puzzle`,
  `height` once each. `tests/conftest.py` patches `CACHE_ROOT`/`STORE_DIR` on the
  `cache`, `dem_store` and `mesh_import` module objects. A re-export shim would take these
  patches while the real module kept the old value, so shims are rejected.
- **Outside `app/`:** `app/server/server.py` (cache, dem_store, onedrive_check);
  `app/session/_terrain_session/_roof_ml.py` (height.train); docstrings in `city2stl/`
  and `geo2stl/`; `notebooks/Height_Prediction.ipynb`, `Train_Height_CNN.ipynb`
  (`app.server.core.height`); `python -m app.server.core.height.train` in
  `height/train.py` and `city2stl/height/train.py`.
- **Docs:** 79 files cite `app/server/core/<m>.py`, 285 of them as `path::symbol`. Some are
  already stale (`core/terrain.py`, `storage.py`, `credentials.py`, `osm.py`,
  `height/service.py` no longer exist); this plan fixes only the ones it moves.
- **F-CLOUD** plans `app/server/core/jobs/` as a package (queue client, worker), so `jobs`
  stays at the core root.

## Target layout

Every module is assigned. Shared infrastructure used by all groups stays at the root.

| Subpackage | Modules |
|---|---|
| `core/` (root, unchanged) | `jobs`, `inflight`, `validation`, `responses`, `onedrive_check`, `defaults` (new, from F-DEFAULTS, which runs first) |
| `core/storage/` | `db`, `cache`, `region_tags`, `printed_models` |
| `core/dem/` | `dem_store`, `dem_cache`, `tile_store`, `landcover`, `river_lines` |
| `core/registration/` | `mesh_import`, `plate_registration`, `plate_align`, `photo_solve` |
| `core/city/` | `city_data`, `city_fetch_tasks`, `landmarks`, `skyline_runs`, `benchmark_scores`, `height/` |
| `core/export/` | `export`, `export_params`, `export_tasks`, `preflight`, `puzzle`, `cut`, `recipe`, `slicer`, `cura_settings`, `frame_params`, `city_model_task`, `terrain_height` |

Changes from the first proposal, argued by imports: `city_model_task` and `terrain_height` go
to `export/` (they are export pipelines and sit inside the export cycle); `landcover` and
`river_lines` are terrain layers and go to `dem/`; `frame_params` goes to `export/` (its only
callers are export and the frame tests). Package-level dependency order after the move is
`storage <- registration <- city <- export` and `storage <- dem <- export`, with no
package-level cycle; the intra-`export/` cycles stay function-level as today.

The `dem/` subpackage name is decided: keep `dem/` (no rename to `terrain/`).

Module names stay the same (`core/export/export.py` is acceptable; renaming is a separate
change). Each subpackage `__init__.py` is empty: no re-exports, so `import app.server.core.export`
keeps meaning one module and patch targets stay unambiguous.

## Steps

Each step moves one subpackage with `git mv`, rewrites every importer, runs its tests, and is
committed on its own. Rewrite with a regex over `*.py`, `*.ipynb`, `*.md`, `Makefile`:
`app.server.core.<m>` to `app.server.core.<pkg>.<m>`, `from app.server.core import <m>` to
`from app.server.core.<pkg> import <m>`, and `app/server/core/<m>.py` to
`app/server/core/<pkg>/<m>.py`. Check by hand afterwards for multi-name imports
(`from app.server.core import a, b`, e.g. `app/server/routers/skyline.py:22` imports `jobs, skyline_runs`, one root module and one moved one) and relative path math (`Path(__file__).parents[n]`). Run tests as `~/.venvs/map2stl/Scripts/python -m pytest ...` from the worktree root, never bare `pytest`.

0. **Guard.** Add `tests/test_core_layout.py`: imports every module under `app.server.core`
   with `pkgutil.walk_packages` (catches a top-level cycle at import time) and asserts no
   `.py` file other than the root list above sits directly in `core/`. Initially the second
   assert lists the current flat set; each later step shrinks it.
   Files: `tests/test_core_layout.py`.
1. **`registration/`** (smallest blast radius: 1–7 importers each).
   Files: the four modules; `app/server/routers/` callers (plates, photo, registration);
   `app/server/core/landmarks.py`; `tests/conftest.py` (`mesh_import` `CACHE_ROOT` patch);
   tests naming these modules; docs citing them.
2. **`dem/`.** `tile_store.py::CONFIG_PATH` uses `parents[3]`; after the move it needs `parents[4]`.
   Files: five modules; `app/server/server.py`; `app/server/routers/_terrain/*.py`,
   `routers/settings.py`; `core/export_params.py`, `core/cut.py`; `tests/conftest.py`
   (`dem_store.STORE_DIR`); `tests/test_geo2stl/test_dem_store.py`, `test_frame.py`, `test_river_lines.py`
   and others found by grep; docs.
3. **`city/`** including `height/` (`python -m app.server.core.city.height.train`). `height/train.py` default model path uses `parents[5]`; after the move it needs `parents[6]`.
   Files: six modules plus `height/`; routers (cities, skyline, benchmark, reports);
   `core/preflight.py`, `city_model_task.py`, `terrain_height.py`;
   `app/session/_terrain_session/_roof_ml.py`; `city2stl/height/train.py` docstring;
   the two notebooks; the 24 `"app.server.core.city_data…"` string patches; docs.
4. **`export/`** (largest: 12 modules, about 60 importing files).
   `tests/conftest.py` reads `sys.modules.get("app.server.core.export_tasks")` (~lines 186 and 200): change both to the new path, since a stale string returns `None` silently.
   Files: twelve modules; `tests/conftest.py`; routers (export, print, cities, terrain); `app/session/`;
   `city2stl/city_model.py`, `geo2stl/water_layers.py` docstrings; tests; docs.
5. **`storage/`** last, because `cache` has 36 importers and `tests/conftest.py` patches it
   in two fixtures; by now every other importer has its final path.
   Files: four modules; `app/server/server.py`; every `from app.server.core.cache import`;
   `tests/conftest.py`; the 15 `"app.server.core.cache…"` string patches.
   Check `printed_models.py`: its `parents[3]` math (comment at the top) gains one level.
6. **Docs pass.** `docs/INDEX.md` (locator rows and "where to edit"), `docs/reference/overview.md`,
   `docs/reference/packages.md` (add the subpackage table above), and a grep for any
   remaining `app/server/core/<moved>.py` or `app.server.core.<moved>` string. Run the doc
   link check. Run `graphify update .` once.
   Files: docs only.
7. **Core must not import routers** (found by the import graph, 2026-12-30). Two lazy imports run
   upward: `app/server/core/export_params.py` imports
   `app/server/routers/composite.py::compute_composite_dem`, and
   `app/server/core/skyline_runs.py` imports `app.server.routers.reports`. Move the work those
   functions do into core (a `core/composite.py` or the matching subpackage; the reports helper
   next to `skyline_runs`), leave the routers as thin wrappers, and add an assertion to
   `tests/test_core_layout.py` that no module under `app/server/core/` imports
   `app.server.routers`. Run it before step 1 so the moves carry no upward edge.
   Files: the two core modules, `routers/composite.py`, `routers/reports.py`, the new core
   module(s), their tests, `tests/test_core_layout.py`.

## Files touched

Listed per step above. No step touches `city2stl/` or `geo2stl/` code, only docstrings.

## Tests

- Per step: `tests/test_core_layout.py`, plus every test file that the step's grep found
  (they are the ones that import or patch a moved module), with a timeout.
- After step 5, once: the full Python suite and the Playwright e2e export test, in the main
  thread (they exercise router imports and the export pipeline end to end).
- `python -c "import app.server.server"` after every step (startup imports everything).

## Risks

- **No-op patches.** A string patch left on an old path usually fails loudly
  (`ModuleNotFoundError`), but `sys.modules.get("<old path>")` returns `None` and
  `monkeypatch.setattr` on a stale alias does nothing. Without shims the old module does not
  exist, which makes most of these fail; grep for the `sys.modules` form too. Do not add shims.
- **Lazy imports hide breakage.** Many imports are inside functions (`export_tasks._run`,
  `preflight`, `export_params.resolve_dem`). An unconverted lazy import fails only when that
  path runs. The regex rewrite catches the text; the step-0 import test does not. Mitigation:
  after each step, `grep -rn "app.server.core.<moved>"` and `grep -rn 'sys.modules' tests/` (for `"app.server.core.<moved>"` strings) must show no old path.
- **Concurrent branches.** `origin/lidar-fill`, `origin/local-stores`, `origin/stores-sqlite`
  each carry one unmerged commit under `app/server/core/`; whoever merges later rebases
  across renames (git follows `git mv` for content, but new imports need rewriting).
  Land each step promptly and announce the order.
- **`benchmark_scores.py`** loads `skyline.scripts.10_benchmark` by name; unaffected
  here, but F-SKYLINEPKG rewrites that string. Coordinate order if both run together.
- **`printed_models.py` and any other `__file__` path math** shift by one directory level.

## Acceptance

- `app/server/core/` root holds only `__init__.py`, the six root modules and the five
  subpackages; `tests/test_core_layout.py` enforces it.
- `grep -rn "app\.server\.core\.\(<every moved name>\)\b"` returns only new paths.
- Full suite green; the server starts and an export runs.
- `docs/INDEX.md`, `overview.md`, `packages.md` point at the new paths; doc link check clean.
