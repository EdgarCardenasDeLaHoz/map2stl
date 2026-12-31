# F-CONFIG — One typed settings module for environment variables

_Proposed 2026-12-30 from the design comparison. Status: done 2026-12-31 (steps 0-10; reference: [environment.md](../../reference/environment.md))._

Scope: 25 `MAP2STL_*` environment variables (plus 3 `STRM2STL_*` aliases and ~20 third-party names) are read with `os.environ.get` in about 20 modules, each with its own default, truthiness rule and import-time or call-time timing, and no page lists them. This plan adds one typed, stdlib-dataclass settings registry (`geo2stl/settings.py` for library variables, `app/server/settings.py` composing it for app variables), moves readers onto it module by module, gives tests a fixture instead of `monkeypatch.setenv` plus reload, and generates the reference table from the registry.

## Evidence

Counted 2026-12-30 (`grep -rn "environ|getenv"` over `app geo2stl city2stl`, tests and `skyline` excluded). Paths are post-[F-CORESPLIT](F-CORESPLIT-core-subpackages.md) and [F-SKYLINEPKG](../active/F-SKYLINEPKG-skyline-own-package.md). "Import" = read once at module import; "call" = read on every call.

| Variable | Read in (`path::symbol`) | When | Owner |
|---|---|---|---|
| `MAP2STL_CACHE` (alias `STRM2STL_CACHE`) | `geo2stl/cache.py::_CACHE_ENV` → `CACHE_ROOT` | import | geo2stl |
| `MAP2STL_IMAGES` | `geo2stl/cache.py::image_dir` | call | geo2stl |
| `MAP2STL_OFFLINE` | `geo2stl/net.py::OFFLINE_ENV`, `::offline` | call | geo2stl |
| `MAP2STL_NET_USAGE_FILE` | `geo2stl/net.py` usage path | call | geo2stl |
| `MAP2STL_GOOGLE_USAGE_FILE` | `geo2stl/google_usage.py` | call | geo2stl |
| `MAP2STL_TEST_MODE` | `app/server/config.py::TEST_MODE` (import), `server.py` (import), `geo2stl/sat2stl.py` (call) | both | app + geo2stl |
| `MAP2STL_CITY_CACHE` | `city2stl/model_cache.py` (enabled flag) | call | city2stl |
| `MAP2STL_GPU_LOCK` | `city2stl/resources.py` (`off` disables) | call | city2stl |
| `MAP2STL_SKIP_RESOURCE_WAIT` | `city2stl/resources.py` | call | city2stl |
| `MAP2STL_SKYLINE_REPORTS`, `MAP2STL_REGION_REPORTS_DIR` | `city2stl/panorama_heights.py::_ROOT_ENVS`; second also `routers/reports.py` | call | city2stl + app |
| `MAP2STL_PHOTO_ANNOTATIONS_DIR` | `panorama_heights.py::_PHOTO_ENV`, `core/registration/photo_solve.py` | call | city2stl + app |
| `MAP2STL_PHOTO_REGIONS_FILE` | `core/registration/photo_solve.py` | call | app |
| `MAP2STL_DB_PATH` | `core/storage/db.py::DB_PATH` | import | app |
| `MAP2STL_MICROPOLITAN_DIR` (alias `STRM2STL_…`) | `app/server/config.py::MICROPOLITAN_STL_DIR`; cited in `core/registration/mesh_import.py` | import | app |
| `MAP2STL_BENCHMARK_SCORES_DIR` | `core/city/benchmark_scores.py` | call | app |
| `MAP2STL_CURA_DIR` | `core/export/export/slicer.py`; cited in `routers/print.py` | call | app |
| `MAP2STL_GCODE_DIRS`, `MAP2STL_PRINTED_DIRS` | `core/storage/printed_models.py` (path lists) | call | app |
| `MAP2STL_REGISTRATION_REPORT_ROOTS` (alias `STRM2STL_…`) | `routers/reports.py` | call | app |
| `MAP2STL_USAGE_DIR`, `MAP2STL_USAGE_LOG` | `routers/usage.py` | call | app |
| `MAP2STL_CACHE_PRUNE`, `MAP2STL_NO_CACHE_MAINTENANCE` | `app/server/server.py` startup function (~73, ~91) | call (read each time the startup function runs, not at import) | app |
| `MAP2STL_TRUTH_WORKERS` | `skyline/config.py` env table | call | skyline (out of scope, listed only) |

`MAP2STL_DIR` / `MAP2STL_ROOT` hits are Python constants, not variables. Third-party names read in the same packages: `STRM_H5_ROOT` (`app/server/config.py`, `geo2stl/dem_h5.py::_H5_SRTM_ROOT` after [F-SPLITFILES](F-SPLITFILES-giant-modules.md) 14 (`geo2stl/dem.py` today), `city2stl/registration/align_paths.py`), `OPENTOPO_API_KEY` (`geo2stl/opentopo.py`), `GOOGLE_MAPS_API_KEY`, `GOOGLE_MAPS_SIGN_SECRET`, `GOOGLE_STREETVIEW_API_KEY`, `FLICKR_API_KEY`, `EARTHENGINE_TOKEN`, `GOOGLE_APPLICATION_CREDENTIALS`, `MAPS_ROOT`, `ALIGN_DATA_DIR`, `GEOPOSE_*`, `CURA_ENGINE_SEARCH_PATH`, `CITY2STL_OB25D_DIR`, thread-count vars written by `city2stl/resources.py`.

- **Truthiness differs per reader:** `== "1"`, `not in ("0","false","off","no")`, `in {"1","true","yes","on"}`, `.lower() == "off"`, `.strip() in ("", "0")`.
- **Tests:** 19 test files `monkeypatch.setenv("MAP2STL_…")`; `tests/conftest.py` sets `MAP2STL_TEST_MODE` and `MAP2STL_SKIP_RESOURCE_WAIT` in `os.environ` at import, and a fixture sets the Google-usage, skyline-reports and photo-annotation paths.
- **Dependencies:** `pydantic-settings` is not installed (checked in the venv); Pydantic 2.12.5 is.
- **Overlap:** [F-DATADIR](../active/F-DATADIR-portable-data-dir.md) step 3 planned an `app/server/settings.py` `BaseSettings` (pydantic-settings, layered env → `.env` → per-PC config → defaults). This plan delivers the env layer of that object with the stdlib; F-DATADIR's `.env` / config-file layers and `DATA_DIR` fallbacks build on it later.

## Decisions

- **Decided 2026-12-30 (user):** stdlib dataclasses win over pydantic-settings; this plan replaces F-DATADIR step 3.
- **Stdlib frozen dataclasses**, no new dependency. One `Var` registry row per variable: `name`, `aliases`, `field`, `parse` (`flag`, `path`, `path_list`, `int`, `str`), `default`, `owner`, `doc`. Parsers keep each variable's **current** truthiness (registry records it); a later step may unify flags, as a visible behaviour change.
- **Libraries never import `app`:** `geo2stl/settings.py` holds geo2stl and city2stl variables; `app/server/settings.py::AppSettings` composes `LibrarySettings` and adds app variables.
- **Timing preserved:** `current()` returns a cached object, rebuilt when the raw values of the registered names change (a tuple compare, ~30 lookups), so today's call-time readers still see a changed environment; import-time constants stay import-time (`DB_PATH = current().db_path` at module level). `override(**fields)` is a **single global override slot** consulted before the env tuple, not a `contextvar`: settings are read from worker threads (export and job threads, `run_sync`) that a contextvar would not reach. It is test-only, set and cleared by the fixture.
- **Secrets stay out:** API keys are listed in the doc table (name, owner) but not stored on the object; their readers (`geo2stl/opentopo.py`, Google providers, [F-KEYS](../active/F-KEYS-keys-and-folders-panel.md)) keep them.

## Steps

One agent per step. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; new tests in the [F-TESTLAYOUT](F-TESTLAYOUT-tests-mirror-packages.md) folders.

| # | Step | Files touched |
|---|---|---|
| 0 | **Decided 2026-12-30 (user):** stdlib dataclass supersedes F-DATADIR step 3's pydantic-settings choice; F-DATADIR step 3 now points here (done) | none |
| 1 | **Library registry.** `geo2stl/settings.py`: `Var`, `LIBRARY_VARS`, `LibrarySettings`, `current()`, `override(**fields)` context manager. Test each parser against today's reader on a truth table (`"1"`, `"true"`, `"off"`, `""`, unset) | `geo2stl/settings.py` (new), `tests/test_geo2stl/test_settings.py` (new) |
| 2 | **App registry.** `app/server/settings.py`: `APP_VARS`, `AppSettings(library=…)`, `current()`. `app/server/config.py` constants (`TEST_MODE`, `MICROPOLITAN_STL_DIR`, `H5_SRTM_ROOT`) read from it, same names exported | `app/server/settings.py` (new), `app/server/config.py`, `tests/test_server/test_app_settings.py` (new) |
| 3 | **Test fixture.** `tests/conftest.py::settings_override` (wraps `override`, both registries); conftest's own `os.environ[...]` writes stay (subprocesses read them) | `tests/conftest.py` |
| 4 | **geo2stl readers:** `cache.py`, `net.py`, `google_usage.py`, `sat2stl.py`, `dem_h5.py::_H5_SRTM_ROOT` (the module [F-SPLITFILES](F-SPLITFILES-giant-modules.md) step 14 creates; runs after it) | those modules, their tests |
| 5 | **city2stl readers:** `model_cache.py`, `resources.py`, `panorama_heights.py`, `registration/align_paths.py` (`STRM_H5_ROOT` only) | those modules, their tests |
| 6 | **app core readers:** `storage/db.py`, `storage/printed_models.py`, `export/slicer.py`, `city/benchmark_scores.py`, `registration/photo_solve.py`, `registration/mesh_import.py` | those modules, their tests |
| 7 | **app routers + startup:** `routers/reports.py`, `routers/usage.py`, `routers/print.py`, `server.py` (prune / maintenance / test-mode; the prune and maintenance variables are call-time reads in the startup function and stay so) | those modules, their tests |
| 8 | **Tests migrate** from `monkeypatch.setenv("MAP2STL_…")` (+ `importlib.reload`) to `settings_override`, 19 files in two agents (server / library). **Own batches** (see [F-ARCH2](../active/F-ARCH2-execution-order.md): 8a server tests, 8b library tests), separate from steps 9–10, because it edits 19 test files across folders | those test files |
| 9 | **Guard.** Test fails on any new `os.environ`/`getenv` of a `MAP2STL_`/`STRM2STL_` name outside the two settings modules (`skyline/` excepted). Flat repo-wide guard: on [F-TESTLAYOUT](F-TESTLAYOUT-tests-mirror-packages.md)'s root allow-list | `tests/test_settings_guard.py` (new) |
| 10 | **Generated reference.** `scripts/gen_settings_doc.py` renders both registries (name, aliases, default, parse, owner, meaning; plus the third-party table) to `docs/reference/environment.md`; a test fails if the file is stale. `docs/INDEX.md` row; F-DATADIR step 3 note. `test_settings_doc.py` is a flat doc-freshness guard on the same root allow-list | `scripts/gen_settings_doc.py` (new), `docs/reference/environment.md` (new), `tests/test_settings_doc.py` (new), `docs/INDEX.md`, `docs/plans/active/F-DATADIR-portable-data-dir.md` |

## Tests

- Step 1–2 truth-table tests prove each parser equals the reader it replaces.
- Steps 4–7: touched modules' tests, run once with the env var set and once through `settings_override`.
- Step 9 guard and step 10 doc test join the full suite.

## Risks

- **Import-time readers** (`CACHE_ROOT`, `DB_PATH`, `MICROPOLITAN_STL_DIR`, `TEST_MODE`) stay frozen at import, as today; `override` cannot move them after import. Tests that need it keep their current reload until F-DATADIR turns them into call-time lookups; step 8 lists them.
- **Subprocess workers** (exports, skyline runs) inherit `os.environ`, not the override; `override` is test-only and the fixture also sets the env var when a test spawns a process.
- **`MAP2STL_CACHE` drives cache keys' location, not keys:** no cache entry moves; the pinned-key test from [F-BBOX](../active/F-BBOX-one-bbox-type.md) step 2 still applies.
- **Overlap with F-DATADIR** (same `config.py`, `cache.py`, `db.py` lines): F-DATADIR steps 1–2 run after this plan and change only fallbacks in the registry rows.

## Acceptance

- Every `MAP2STL_*` / `STRM2STL_*` read in `app geo2stl city2stl` goes through `geo2stl/settings.py` or `app/server/settings.py` (guard test).
- `docs/reference/environment.md` generated and current; no test uses `monkeypatch.setenv("MAP2STL_…")`.
- Full suite green; behaviour per variable unchanged (truth-table tests).
