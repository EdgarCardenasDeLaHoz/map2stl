# F-TESTLAYOUT — Test folders that mirror the packages

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 11, steps 0-4; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: move the 215 test modules that sit flat in `tests/` into one folder per package
(`test_geo2stl`, `test_city2stl`, `test_skyline`, `test_photo_label`, `test_server`,
`test_session`, `test_tools`; never a folder named after an importable package), so a reader
finds a package's tests without grepping. Test content does not change; only locations, the
few paths computed from `__file__`, and the doc and config pointers move.

## Evidence

- **Layout today** (2026-12-30): 215 `tests/test_*.py` plus `tests/conftest.py`; subfolders
  `e2e/` (has `__init__.py`, own `conftest.py`), `fixtures/` (`frame_cases.json`), `js/`
  (vitest), `manual/` (not collected), `test_height/` (17 tests, `__init__.py`, own
  `conftest.py`). No `tests/__init__.py`, so pytest (9.0.2, default `prepend` import mode)
  imports each flat test as a top-level module named by its basename.
- **Classification** by each file's own imports (`(from|import) skyline|
  photo_label|city2stl|geo2stl|app.server|app.session|tools`, indented imports
  included), first match wins in the order photo_label, skyline, tools, session-only,
  server, city2stl, geo2stl:

  | Target | Files | Note |
  |---|---|---|
  | `tests/test_server/` | 69 | 31 import only `app.server`; 38 also import `city2stl`/`geo2stl` |
  | `tests/test_skyline/` | 58 | imports `skyline` (F-SKYLINEPKG counted 70 incl. photo_label) |
  | `tests/test_city2stl/` | 36 | plus `test_height/` moved whole to `tests/test_city2stl/test_height/` |
  | `tests/test_geo2stl/` | 23 | |
  | `tests/test_photo_label/` | 17 | `test_photo_label_*` (load `tools/photo_label/server.py`) and `test_photo_solve_router.py`, `test_photo_align_cache_fixes.py`; see F-PHOTOLABEL |
  | `tests/test_session/` | 3 | `test_session_default_dem_source.py`, `test_session_e2e.py`, `test_copernicus_aws.py` |
  | `tests/test_tools/` | 3 | `test_score_export_heights.py`, `test_ml_blind_t37.py`, `test_ml_blind_t38.py` (load `tools/ml/*.py` by path) |
  | stays in `tests/` | 5 | no package import |

- **Ambiguous, decide by subject not import** (step 1 records the call per file):
  `test_copernicus_aws.py` (subject is `geo2stl.copernicus_aws`, imports the session too:
  geo2stl); `test_panorama_heights.py` (city2stl + server + session: city2stl);
  `test_benchmark_router.py`, `test_routes_benchmark_edges.py`, `test_skyline_runs.py`,
  `test_skyline_service.py`, `test_skyline_tier_display.py` (skyline + `app.server`: server
  for the two router tests, skyline for the rest); the 38 server+library files (rule: if the
  test drives a `TestClient` or a router it is server, else the library); the five with no
  package import: `test_network_guard.py`, `test_source_quality.py` (repo-wide guards, stay at
  root), `test_index_no_external_hosts.py`, `test_static_route.py`, `test_region_settings.py`
  (server).
- **Tests import other tests by basename**: `test_builtup_layer`, `test_city_preview_only`,
  `test_coarse_min_area`, `test_overpass_remark`, `test_export_pieces`, `test_landmarks_api`,
  `test_landmarks_reference`, `test_terrain_height_cache`, `test_trail_groove` import helpers
  from `test_city_data_cache`, `test_city_model_reduce_cache`, `test_city_preview_only`,
  `test_puzzle_export`, `test_city_model`, `test_landmarks`, `test_terrain_height`,
  `test_canopy`. Under `prepend` each folder goes on `sys.path` separately, so an import only
  resolves within the same folder. All pairs land together except `test_landmarks_reference`
  (city2stl) importing `test_landmarks` (server).
- **`__file__` paths** (28 files): 22 use `Path(__file__).resolve().parents[1]` as the repo
  root (photo_label tests, `test_ml_blind_t3*`, `test_reference_cities`, `test_resources`,
  ...), `test_source_quality.py` uses `.parent.parent`, `test_frame.py` uses
  `Path(__file__).parent / 'fixtures'`. All become one level deeper.
- **Package-name shadowing (reproduced).** A folder `tests/geo2stl/` (with or without
  `__init__.py`) shadows the real `geo2stl` once `tests/` is on `sys.path` (a namespace package
  in the first case, a regular package in the second); the same for `city2stl`, `skyline`,
  `photo_label`, `tools`, `session`, `server`. So no folder under `tests/` may be named like
  a top-level importable name; the `test_` prefix avoids it.
- **Duplicate basenames:** only `test_session_e2e.py` (flat and in `test_height/`, which is
  a package, so no clash today). Flat basenames are unique by construction.
- **Config:** `pytest.ini` `testpaths = tests ../numpy2stl/tests`, `norecursedirs = tests/e2e
  tests/manual`, `addopts` and markers are path-free; recursion picks up new folders.
  `tests/conftest.py` fixtures (`client`, `tmp_data_dir`, autouse `_block_network`,
  `_isolate_*`) apply to every subfolder by directory scope. `.githooks/pre-push` and
  `.github/workflows/ci.yml` run bare `pytest`; `Makefile` names `tests/` for ruff and
  `tests/test_regions.py` in a usage comment; `tools/photo_label/static/geo.js` comment names
  `tests/test_photo_label_register.py`.
- **Docs:** `docs/index/entry-points.md` (2 mentions, folder level); 56 docs outside
  `plans/done`, `history`, `archive` name a `tests/test_*.py` path (243 mentions), led by
  `docs/index/*.md`, `docs/decisions/*.md`, active plans, `docs/INDEX.md`, `docs/issues.md`.

## Decisions

- **Order:** runs after F-CORESPLIT and F-SKYLINEPKG (and F-PHOTOLABEL), so the moves here are
  by final package names and no test is moved twice. Skyline tests go to `tests/test_skyline/`,
  not inside the `skyline/` package: installed packages stay test-free, one `testpaths`.
- **Folders are named `tests/test_<pkg>/`** and carry no `__init__.py`; keep `prepend`.
  `--import-mode=importlib` would allow duplicate names but breaks the test-to-test imports
  and `sys.modules` patches; not worth it while basenames are unique. Step 0 adds a guard.
- **No per-folder conftest** unless a folder needs its own fixture; root fixtures stay put.
- **Repo root in tests:** rewrite `parents[1]` to `parents[2]` mechanically, not a helper
  module (a helper in `tests/` is not importable from subfolders under `prepend`).

## Steps

Runs last of the code plans, as one agent (see [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md)). Test commands: `~/.venvs/map2stl/Scripts/python -m pytest ...` from the worktree root.

0. **Guard.** Add `tests/test_layout.py`: fails on a duplicate test basename anywhere under
   `tests/`, on any `tests/` subfolder named like a top-level importable name (`geo2stl`, `city2stl`,
   `skyline`, `photo_label`, `app`, `tools`, ...), and on a
   `test_*.py` left flat in `tests/` that is not in an allow-list (the root guards).
   **Root allow-list** (a plain tuple in `test_layout.py`; names may not exist yet, the guard only
   fails on a flat file missing from it): `test_layout.py`, `test_network_guard.py`,
   `test_source_quality.py`, and the repo-wide guards other plans create: `test_import_rules.py`
   ([F-IMPORTS](F-IMPORTS-import-structure.md)), `test_bbox_conventions.py`
   ([F-BBOX](../active/F-BBOX-one-bbox-type.md) 9), `test_audit_broad_except.py`
   ([F-ERRORS](../active/F-ERRORS-explicit-errors.md) 1), `test_settings_guard.py` and `test_settings_doc.py`
   ([F-CONFIG](../active/F-CONFIG-one-settings-module.md) 9–10), `test_core_layout.py`
   ([F-CORESPLIT](F-CORESPLIT-core-subpackages.md)), `test_cache_table_doc.py`
   ([F-CACHEREG](../active/F-CACHEREG-one-cache-registry.md) 6). A plan that later adds another flat guard
   adds its name to this tuple in the same commit. Tests of `scripts/` tooling that are not
   repo-wide guards (e.g. `test_pyright_baseline.py`) go in `tests/test_tools/`; there is no
   `tests/test_scripts/`.
   Files: `tests/test_layout.py`.
1. **Manifest (read-only).** Re-run the classifier on the post-move tree; write the per-file
   target table, resolve the ambiguous list above; record the baseline (`pytest -q
   --co | tail -1`, pass count). Keep each helper-import cluster (see the test-to-test imports
   above) in one folder, e.g. `test_city_data_cache` with `test_coarse_min_area`, and
   `test_builtup_layer` with its helper source; where a cluster would split, move the helper
   into a `conftest.py` fixture instead. Flat tests that other plans create after this
   evidence was taken (`test_core_layout.py`, `test_net*.py`, `test_defaults.py`) are
   classified when the manifest is made, not from this list.
   Files: none (table goes in the step 2 commit message).
2. **Move, one commit.** `git mv` per the manifest; move `test_landmarks_reference.py` with
   `test_landmarks.py` (server); rewrite `parents[1]` to `parents[2]` and the two `.parent`
   forms. Files: `tests/**`.
3. **Pointers.** `Makefile` comment, `geo.js` comment, `docs/index/entry-points.md`, every
   `docs/index/*.md`, `docs/INDEX.md`, `docs/decisions/*.md`, active plans, `docs/issues.md`
   (scripted path rewrite from the manifest; leave `plans/done`, `history`, `archive`).
   Files: docs, `Makefile`, `tools/photo_label/static/geo.js`.
4. **Graph.** `graphify update .`.

## Tests

- After step 2: collection count and pass count equal the step 1 baseline; `-n 6` run
  (xdist) passes; `pytest tests/test_server` and each folder alone pass (catches a missed
  cross-folder test import). `pytest tests/e2e -o addopts=""` still collects.
- After step 3: the doc link check (`claude/scripts/`) reports no new broken links; a grep
  for `tests/test_` in live docs lists only root guards.

## Risks

- **Parallel branches** adding flat tests after the move: the step 0 guard fails them with
  the target folder named.
- **Hidden cross-folder imports** inside functions (e.g. `test_export_pieces.py:101`) only
  fail when that test runs; the per-folder runs in Tests catch them.
- **numpy2stl tests** share the run (`../numpy2stl/tests` is a package named `tests`); a
  future `tests/__init__.py` here would collide with it. The guard forbids one.

## Acceptance

- `tests/` holds only `conftest.py`, the root guards, and the folders above; the pass count
  is unchanged; every live doc pointer to a test file resolves.
