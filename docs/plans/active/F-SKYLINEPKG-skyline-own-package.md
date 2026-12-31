# F-SKYLINEPKG — Move skyline out of city2stl into its own package

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user)._

_Progress 2026-12-31: steps 1-4 and 6 done (batch 7); step 5 (move the untracked `city2stl/skyline/runs/` to `skyline/runs/` on each PC) is a user step in the OneDrive checkout._

Scope: move `city2stl/skyline/` (167 tracked files) to a top-level package `skyline/` beside
`city2stl/`, in one atomic commit that rewrites every importer. The pipeline's behaviour,
outputs and on-disk run layout stay the same; only the import path and the code's location move.

## Evidence

- **Importers outside the package** (files, 2026-12-30): `tests/` 70; `city2stl/photo_label/` 10;
  `city2stl/height/satellite/` 4; `city2stl/` 2 (`cadastre_towers.py`, `panorama_heights.py`);
  `city2stl/height/providers/` 1; `city2stl/registration/scripts/` 1;
  `app/server/core/` 3 (`benchmark_scores.py`, `photo_solve.py`, `skyline_runs.py`);
  `app/server/routers/reports.py`; `tools/photo_label/` 2; `tools/align_tool/` 1;
  `geo2stl/` 2 (`google_usage.py`, `imagery.py`, docstrings); `Makefile`; `pyproject.toml`.
  `app/server/routers/skyline.py` does not import it directly (it goes through `skyline_runs`).
- **Inside the package:** 69 files use the absolute `city2stl.skyline.` path (imports,
  logger names, `python -m` usage lines); the rest use relative imports, none of which climb
  above the package.
- **Two-way dependency with city2stl.** Skyline imports `city2stl.height` (37 sites),
  `city2stl.resources` (15), `city2stl.heights` (3), `city2stl.fetch` (3). In the other
  direction `city2stl/photo_label/*` imports `skyline.camera_solver`, `photo_view`,
  `pano_camera`, `_pano.roof_fit`, `_core.segmentation`; `city2stl/cadastre_towers.py` and
  `city2stl/height/satellite/readings.py` import `_core.tiers`. All city2stl-side imports of
  skyline are module-level in photo_label and lazy elsewhere; `city2stl/__init__.py` imports
  nothing from skyline, so there is no import-time cycle.
- **Dynamic import by string:** `app/server/core/city/benchmark_scores.py` calls
  `importlib.import_module("city2stl.skyline.scripts.10_benchmark")`;
  `scripts/10_benchmark.py` spawns `-m city2stl.skyline.scripts.08_region_skyline_pdf`.
- **Path math that changes with depth** (`city2stl/skyline/x.py` to `skyline/x.py` is one
  level shallower): `region_data.py::REGIONS_DB` (`parents[2] / "data.db"`),
  `scripts/08_region_skyline_pdf.py`, `09_height_trace.py`, `10_benchmark.py` (`ROOT =
  parents[3]`), `scripts/19_refresh_survey_truth.py` (`RUNS.parents[2] / "cache"`).
  Package-relative paths (`parent / "runs"`, `"sites"`, `"data"`) are unaffected.
  `_core/util.py` already searches upward for the project root.
- **Untracked data inside the package:** `runs/` (git-ignored; GBs in the OneDrive checkout,
  empty in worktrees) and `sites/` (ignored, but 36 files are tracked). `git mv` moves only
  tracked files.
- **Packaging and config:** `pyproject.toml` `[tool.setuptools.packages.find] include` lists
  `city2stl*`; `[tool.setuptools.package-data] "city2stl.skyline" = ["data/*.csv"]`.
  `.gitignore` has `city2stl/skyline/runs/` and `city2stl/skyline/sites/`. `Makefile`
  target cleans `city2stl/skyline/runs`. `mkdocs.yml` mentions the skyline README.
- **Stored paths in data:** `data/height_intervals.json` records report paths as
  `city2stl/skyline/runs/...`; `_pano/stage_cache.py` hashes module file bytes, so the
  import rewrite invalidates the stage cache once.
- **Docs:** 58 files, 306 mentions (14 in `docs/plans/done/skyline`, 5 in `archive/skyline`,
  14 active plans, `docs/INDEX.md` lines 49, 72, 145, `docs/reference/packages.md` line 112).
- **Precedent:** F-ARCH moved `city2stl/skyline/height/` to `city2stl/height/` with a
  one-release re-export shim that was later removed.
- **Branches:** last commits on the path are `dde6270`, `48806d1`; no local or remote branch
  has unmerged commits under `city2stl/skyline/` as of 2026-12-30 (checked with
  `git log arch-improvements..<branch> -- city2stl/skyline`). Recheck before the move.

## Decisions

- **Name and place:** `skyline/` at the repo root (a peer of `city2stl/`, `geo2stl/`), not
  `tools/skyline` (it is a library the app imports, not a tool). Step 1 checks that no
  installed distribution already provides a `skyline` module.
- **No shim.** Every importer is in this repo and gets rewritten. A plain
  `city2stl/skyline/__init__.py` re-export would not cover submodule imports
  (`city2stl.skyline._core.tiers`), and a meta-path alias would make two module objects for
  the same file, which breaks the tests' attribute patches. No notebook imports skyline.
- **Dependency direction stays two-way for now.** Moving `photo_label` or extracting the
  camera geometry (`camera_solver`, `photo_view`, `pano_camera`) into a shared package is a
  separate decision (open question below). This plan documents the edge in `packages.md`.

## Steps

Runs after F-CORESPLIT (it moves `app/server/core/` files this plan rewrites). The F-PHOTOLABEL move follows immediately, in the same batch and never in parallel, because both rewrite `city2stl/photo_label/` imports. Batch order: [F-ARCH2-execution-order](F-ARCH2-execution-order.md).

1. **Preflight (read-only).** Recheck branches; confirm `python -c "import skyline"` fails in
   `~/.venvs/map2stl`; record the test baseline for `tests/test_skyline/test_skyline*.py` and the city2stl
   tests that import skyline. Files: none.
2. **Fix depth-sensitive paths in place,** before the move, so the move commit is purely
   mechanical: replace the fixed `parents[n]` in `region_data.py::REGIONS_DB` and the three
   scripts' `ROOT` with the upward search already in `_core/util.py`, and derive
   `19_refresh_survey_truth.py`'s cache path the same way. Tests stay green at the old path.
   Also fix the seven piecewise path sites that spell the location as separate path parts
   (a regex on `city2stl/skyline` misses them): `city2stl/cadastre_towers.py::_SKYLINE_RUNS`,
   `city2stl/panorama_heights.py` (~lines 94 and 103), `city2stl/photo_label/paths.py::ANNOTATIONS`
   and `::SKYLINE_REPORTS`, `app/server/routers/reports.py::_SKYLINE_RUNS`,
   `tools/eval/score_export_heights.py::TRUTH_DEFAULT`. Use the project-root search, so the
   move does not change them.
   Files: `city2stl/skyline/region_data.py`, `scripts/08_…`, `09_…`, `10_…`, `19_…`,
   `_core/util.py` (export the helper if it is private), and the seven sites above.
3. **The move, one commit.** `git mv city2stl/skyline skyline`; rewrite `city2stl.skyline`
   to `skyline` and `city2stl/skyline` to `skyline`. The rewrite set is
   `git grep -l "city2stl[./]skyline"` over all tracked text files, excluding `docs/history/`
   and `docs/plans/done/` and `archive/`. It includes, by name: `.githooks/pre-push` (its
   `JUNCTIONS` list), `CLAUDE.md`, `app/client/static/js/reports.js`,
   `tools/photo_label/static/geo.js`, `tools/photo_label/server.py`, `Makefile`, `.gitignore`,
   `pyproject.toml` (add `"skyline*"` to `include`, rename the package-data key), `mkdocs.yml`
   and `skyline/data/height_intervals.json`. Covers the importlib string and the `-m` spawn.
   Do not run `pip install -e .` from a worktree (it would repoint the shared venv); `skyline`
   imports from the working directory when tests run as `~/.venvs/map2stl/Scripts/python -m pytest`
   from the worktree root. The editable reinstall happens in the OneDrive checkout on each PC
   after merge (user step, see Risks). Files: everything listed under Evidence.
4. **Docs.** `docs/INDEX.md`, `docs/reference/packages.md` (new top-level entry, the two-way
   edge with city2stl, README link), `docs/reference/overview.md`, `docs/index/skyline.md`,
   active plans; leave `docs/plans/done/` and `archive/` and `docs/history/` as written
   (historical), except fixing links that the doc link check flags. Can share the commit
   in step 3 or follow immediately. Files: docs only.
5. **Local data, OneDrive checkout only.** After merge, move the untracked
   `city2stl/skyline/runs/` to `skyline/runs/` (same volume, a rename) with OneDrive paused,
   or set `SKYLINE_LOCAL_DIR` for the large caches (`local_dirs.py`). Remove the empty
   `city2stl/skyline/` folder left behind. Tell the user to do the same on the other PC.
   Files: none tracked.
6. **Graph.** Update `../.graphifyignore` if it names the old path; `graphify update .`.

## Tests

- After step 2: `tests/test_skyline/test_skyline*.py`, `tests/test_skyline/test_satellite_heights.py`,
  `tests/test_city2stl/test_panorama_heights.py`, `tests/test_server/test_reference_cities.py` at the old path.
- After step 3: the same set, the photo_label and height tests, `tests/test_benchmark*`
  (importlib path), and `python -c "import app.server.server"`; then the full suite once in
  the main thread.
- A grep for `city2stl.skyline` and `city2stl/skyline` outside `docs/plans/done`,
  `archive` and `history` returns nothing.

## Risks

- **Parallel sessions.** Any branch that edits `city2stl/skyline/` after this lands must
  rebase across the rename; git follows renames for content, but new imports and new files
  under the old path need moving by hand. Announce the move and land it in one commit.
- **Untracked `runs/` left behind** in the OneDrive folder would silently start a fresh,
  empty `skyline/runs/`; reports would look missing on the Heights page. Step 5 is required.
- **OneDrive:** a 167-file rename while sync runs can resurrect old copies. Pause sync.
- **Stage cache invalidation:** the first run after the move recomputes cached stages
  (`_pano/stage_cache.py` hashes source bytes). Expected, one-off cost.
- **Reinstall per PC.** After merge, run `pip install -e ".[dev]"` once in the OneDrive checkout on each PC (the editable finder maps the old package list). This is a user step.
- **Generic name:** `skyline` could collide with a future dependency; step 1 checks today.

## Acceptance

- `skyline/` exists at the repo root with history (`git log --follow skyline/service.py`
  reaches pre-move commits); `city2stl/skyline/` is gone.
- After the user's reinstall in the OneDrive checkout, `pip install -e .` exposes `skyline`; `data/*.csv` ships as package data.
- No code reference to `city2stl.skyline` remains; tests and the Heights and Benchmark pages
  work; `docs/reference/packages.md` lists the package and its link to the README resolves.
