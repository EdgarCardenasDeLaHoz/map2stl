# Repos, tooling and docs

Repo names and layout, venvs, test markers, agent scripts, where docs and plans live, and the align tool's pack lookup. Related: [architecture.md](architecture.md).

### 2026-12-31 — Pyright with per-package baselines
- **Decision:** pyright 1.1.414 (npm devDependency, basic mode) checks `geo2stl`, `city2stl`, `app_core` (`app/server/core`) and `app` (the rest) against `typecheck/baseline/<name>.json`, via `scripts/pyright_baseline.py`; the pre-push hook runs every baseline file. `tools` has no baseline; nothing is `strict` yet, since no package reached zero. Mixin methods that return `self` are annotated `-> Self`.
- **Why:** more than half of the functions carry return hints that nothing verified; a baseline lets new errors fail without fixing 1,000+ old ones first.
- **Rejected:** a mypy or pyright baseline with line numbers (churns on every edit); running pyright on `app/server/core` alone (539 bogus undefined-variable errors).
- **Supersedes / superseded by:** —
- **Source:** F-PYRIGHT, approved 2026-12-30.

### 2026-12-31 — Library and app code log; ruff T20 forbids print outside CLIs
- **Decision:** `ruff.toml` selects `T20`; `T201` is ignored per file for tests, `tools/**`, `scripts/**`, registration scripts and CLI modules, and (until their own passes) `skyline/**` and `photo_label/**`. Four SDK display methods carry an inline `# noqa: T201`. Library diagnostics in `city2stl/registration` and `_regions.py` became `logger` calls; `height/train.py`'s `__main__` block became `main(argv=None)`.
- **Why:** prints reached the server console with no level or logger name.
- **Rejected:** a blanket ignore for library code.
- **Supersedes / superseded by:** —
- **Source:** F-LOGGING, approved 2026-12-30.

### 2026-12-31 — Browser suite runs in CI; up to three agents, each in its own worktree
- **Decision:**
  - `.github/workflows/ci.yml` gains an `e2e` job (Windows, test-mode server) that runs `tests/e2e` except `test_visual.py`. Locally only the smoke tests run per batch; the full suite, with the pixel baselines, runs before a risky client push.
  - Up to three implementation agents may run at once, each in its own git worktree under `~/worktrees/`, merged by the main thread. Full suites still run one at a time.
  - F-PREVIEWREUSE step 4 (warm the terrain solid after a preview) and F-UXREVIEW step 10 (build the settings regrouping from the review's mockups) are pre-approved, so they do not stop the batch run.
- **Why:** the full browser suite takes about 14 minutes of local CPU per client batch and blocks every other test run; the shared worktree forced agents onto disjoint files. The PC has 4 cores and 24 GB, so three agents is the ceiling.
- **Rejected:** pixel baselines in CI (they are rendered on the dev PC's GPU and fonts and would differ); three agents in one shared worktree (one agent's broken edit fails another's tests).
- **Supersedes / superseded by:** relaxes the 2026-10-17 "at most two implementation agents" rule in the global CLAUDE.md for this project's batch runs.
- **Source:** user decisions 2026-12-31.

### 2026-12-23 — Every on-disk cache follows MAP2STL_CACHE
- **Decision:** cache folders are built from `geo2stl.cache.CACHE_ROOT`, read at call time:
  HydroRIVERS (`geo2stl/hydrology.py::_cache_dir`), Natural Earth
  (`geo2stl/borders.py::_cache_dir`, `geo2stl/water_layers.py`), roof tiles
  (`city2stl/roof_tiles.py::CACHE`, still overridden by `MAP2STL_IMAGES`), height tiles
  (`app/session/terrain_session.py`) and the photo-label default OSM/DEM
  (`photo_label/regions.py`, `tools/photo_label/paths.py`). Guarded by
  `tests/test_geo2stl/test_cache_root_everywhere.py`.
- **Why:** these paths were built from the module's own location. A worktree of master pointed
  at the shared cache re-downloaded about 1.6 GB of HydroRIVERS into `<worktree>/cache` during a
  composite profile (727 s), and the move of `cache/` out of OneDrive would have done the same on
  every PC. The 2026-10-05 audit had already flagged the hydrology cache.
- **Rejected:** a separate env var per cache (one root is easier to move).
- **Supersedes / superseded by:** —

### 2026-11-01 — The pre-push hook tests a clean checkout of the pushed commit
- **Decision:** `.githooks/pre-push` runs pytest, vitest and eslint in a temporary detached
  worktree of each pushed commit (`~/worktrees/prepush-<sha>/map2stl`, junctions to
  `node_modules`, `cache`, `runs`, `skyline/runs` and `../numpy2stl`), not in the
  working folder.
- **Why:** several agent sessions share one working folder, so the hook was testing other
  sessions' uncommitted work. On 2026-11-01 an untracked skyline test from the panoramic
  session blocked a photo-label push (1 failed, 3115 passed); the same commit passed 3308 tests
  in a clean checkout. GitHub CI also tests a clean checkout, so the two now agree.
- **Rejected:** skipping untracked tests only (misses uncommitted edits to tracked files);
  smoke-only hook relying on CI (failures land after the push); `--no-verify`.
- **Supersedes / superseded by:** —

### 2026-10-05 — Cloud sessions work on small branches from master and never merge
- **Decision:** cloud (claude.ai/code) sessions take tasks from `docs/agents/TASKS.md` (Owner
  `cloud`, Status `todo`) and follow CLAUDE.md › "Cloud agents":
  one task per branch from current `origin/master`, about 10 files, with tests; no deletions
  without the user's approval; skyline, ML, the Edit panel and the shared docs are off-limits
  unless named; repo-and-CPU work only; a local session reviews and merges.
- **Why:** the first cloud audit (2026-10-05) found real bugs (a static-file path traversal
  exposing `config.json`, mesh-import cache wipe, skyline mask, footprint area units), but it
  also duplicated the local F-SKYBENCH and setup work, deleted the ML code the user kept, and
  branched from stale code, which took two merges with 9 conflicts to reconcile.
- **Rejected:** no cloud work (loses the laptop offload and the audit's finds); broad tasks
  like "full audit and fix" (the source of the chaos).
- **Supersedes / superseded by:** —
- **Source:** user, 2026-10-05.


### 2026-10-02 — Faster tests: lazy heavy imports, overlapped pre-push, quicktest for the inner loop
- **Decision:**
  - osmnx (and with it scikit-learn and matplotlib), IPython and pymeshlab load on first use
    (`city2stl/fetch.py::_insufficient_response_error`, `city2stl/osm_raster.py::_ox`,
    `app/session/terrain_session.py`, numpy2stl `processing/boolean.py::_intersect_pymeshlab`).
  - The pre-push hook runs vitest and eslint in the background while pytest runs.
  - `scripts/quicktest.py` runs only the tests the uncommitted changes touch (plus last failures),
    Python and JS at once; the full suite stays in the pre-push hook.
  - pytest stays at `-n 6`.
- **Why:** user asked to use parallelism to cut test and development time (2026-10-02). Measured:
  every Python process spent ~9.4 s importing before running a test (osmnx 3.3 s, IPython 1 s,
  scikit-learn 1.2 s); 10 workers was slower than 6 (115 s vs 80 s) because each worker pays that
  cost and they compete for 12 cores. After: server import ~6.2 s, suite at `-n 6` 48 s (was
  62–80 s), quicktest on a 5-file change 22 s.
- **Rejected:** more xdist workers (slower, above); pytest-testmon (coverage tracking slows every
  run, and its xdist support is limited) in favour of the import-based selection in quicktest.
- **Supersedes / superseded by:** —

### 2026-09-30 — Agent files live in Code/claude/; the graph is found through GRAPHIFY_OUT
- **Decision:** `Code/claude/` holds everything agents write outside the repos: `scripts/`
  (was `Code/agent-scripts/`), `memory-bank/`, `graphify-out/`. `CLAUDE.md`, `AGENTS.md`,
  `.claude/` and `.graphifyignore` stay at the Code root. The user variable `GRAPHIFY_OUT`
  (absolute path to `Code/claude/graphify-out`) points the graphify CLI and its Claude hook there.
- **Why:** the user asked to group the Claude files into one folder for a tidier root. Claude Code
  and other agents load `CLAUDE.md` / `AGENTS.md` / `.claude/` only from the project root, and
  graphify reads `.graphifyignore` from the folder it scans; graphify's output folder is
  configurable only through `GRAPHIFY_OUT` (read at process start, so the app needs a restart).
- **Rejected:** a junction at `Code/graphify-out` (another root entry, and junctions misbehave
  in OneDrive); keeping `graphify-out/` at the root (user chose to move it).
- **Supersedes / superseded by:** refines the 2026-09-27 "agent scripts outside the repos" choice.

### 2026-09-28 — Durable docs live in map2stl/docs, with one index and decisions per topic
- **Decision:**
  - Every durable doc lives in a git repo; `map2stl/docs/` owns the cross-repo [INDEX](../INDEX.md), decisions and plans.
  - One index: doc map, "where to edit", topic → `file::symbol` locator. No folder README stubs.
  - One home per fact type: how it works → `reference/`; why → `decisions/` (one file per topic, see [README](README.md)); what's next → `plans/active/` (finished → `plans/done/`, abandoned → `plans/archive/`); what broke → issues; what happened → `history/`.
  - `history/` is kept but out of the way (no mkdocs nav, still greppable).
  - Cite code as `file::symbol`, not line numbers.
  - `Code/` keeps only CLAUDE/AGENTS/README stubs, `claude/memory-bank/activeContext.md` (volatile, fine unversioned) and `claude/scripts/`.
- **Why:** `Code/` is not versioned, so the index, 13 topic pages and 3.7k lines of decisions had no history; ~35 % of line-number anchors had drifted within weeks; the old decision log was one 3,693-line file.
- **Rejected:** keeping plans and the index in `Code/docs/` (the 2026-08-06 rule) — unversioned and split across two trees.
- **Supersedes / superseded by:** supersedes [2026-08-06 — Plans live in Code/docs](#2026-08-06--plans-live-in-codedocs-not-map2stldocsplans-superseded).
- **Source:** docs reorganization plan (session scratchpad, 2026-09-28).

### 2026-09-27 — The product repo is map2stl, renamed from strm2stl
- **Decision:** folder `Code/map2stl`, venv `~/.venvs/map2stl`, gitdir `~/.gitdirs/map2stl`, GitHub repo `map2stl`; environment variables are `MAP2STL_*` (old names still read); browser keys migrated.
- **How to apply:** on the other PC run `scripts/link-gitdir.ps1` then `scripts/setup-venv.ps1` in map2stl once. The local `origin` URL may still show the old name (GitHub redirects).
- **Supersedes / superseded by:** —
- **Source:** claude/memory-bank activeContext 2026-09-27.

### 2026-09-27 — Agent helper scripts live in Code/claude/scripts, outside the git repos
- **Decision:** scripts Claude writes for rendering, reviewing, screenshotting or documenting go in `Code/claude/scripts/` (with a line in its README, locating the repo relative to themselves). One-off edit scripts stay in the session scratchpad. Outputs they produce for docs (e.g. guide images) may go into the repo.
- **Why:** the user wants the repos to hold the app and libraries only; agent tooling is kept separate but backed up by OneDrive.
- **Rejected:** `map2stl/scripts/` or the libraries.
- **Supersedes / superseded by:** —
- **Source:** user feedback 2026-09-27 (agent memory).

### 2026-09-25 — The venv is ~/.venvs/map2stl, outside OneDrive
- **Decision:**
  - One venv (Python 3.11) at `~/.venvs/map2stl`, built by `map2stl/scripts/setup-venv.ps1` from the shared Projects template; it serves both repos (`pytest.ini` also runs the numpy2stl tests).
  - The script points the repo's nbstripout filter / ipynb textconv at the venv python.
  - Dependencies the old venv had but no list declared were added (matplotlib, pandas, geopandas, osmnx, h5py, psutil, ipython, pymeshlab). torch and other ML packages stay optional; tests that need them skip.
- **Why:** the old `C:\venvs\map2stl` had vanished; a venv under OneDrive gets locked and breaks on the other PC. `.gitattributes` makes nbstripout required, so a dead python path makes `git status`/`add` fail outright.
- **Rejected:** `pip install` of the missing packages without declaring them.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-25 venv entry.

### 2026-09-17 — Code-quality audit phase 1 rules
- **Decision:**
  - Live-network tests are opt-in via the `integration` marker; the default run is `--strict-markers -m "not integration"` in both repos.
  - The roof CNN step in `map2stl/city2stl/roof_classifier.py::classify_roof_shapes` is opt-in (`cnn_model=None` skips it); no named-backbone fallback; checkpoints load with `torch.load(weights_only=True)`.
  - Concurrent identical hydrology/trails requests share one future (`map2stl/app/server/core/inflight.py`); waiters get the same error as the first caller.
  - Server-supplied strings go through `window.escapeHtml` before `innerHTML`.
  - Large structural refactors need a proposal and plan entry first.
- **Why:** the CNN fallback pulled ImageNet weights at run time and its output was never scored.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-17 entry.

### 2026-08-28 — Align-tool packs are looked up across vendor roots and may name their own slug
- **Decision:**
  - `map2stl/tools/align_tool/export_align_data.py::PACK_ROOTS` lists the vendor trees; `find_stl` falls back to the largest STL that is not a label, frame or water slab (miniatures name the plate after the city).
  - `map2stl/tools/align_tool/export_align_data.py::SLUGS` lets a colliding pack name its own slug (`resolve_center` takes a `plate_key`).
  - `map2stl/tools/align_tool/export_align_data.py::COVERAGE_UNKNOWN` packs sweep 0.50-3.07 of nominal instead of 0.78-1.20.
  - The search is seeded on geocoded "Downtown {region}" (`map2stl/tools/align_tool/locate.py::seed_center`), not the bbox midpoint.
  - The Paris miniature stays rejected rather than loosening the gate.
- **Why:**
  - Paris and Philadelphia have both a micropolitan plate and a miniature; derived slugs would overwrite each other's cache, rasters and alignment.
  - A bbox midpoint is dragged by outliers: Denver 11.6 km from LoDo (beyond the ~5.5 + 2.2 km search reach). Seed error: Boston 7285 → 544 m, Denver 11896 → 1133 m, Philadelphia 6842 → 138 m (Paris 691 → 2329 m, still in reach).
  - Paris's OSM window is 67.6 % building vs a 40.3 % plate (every passing plate ≤ 0.49). Erosion, gradient matching and 62.5 m cells all put it near Concorde/Invalides, but none lifts agreement above 4 of 16: position recoverable, confidence not.
- **Rejected:** mask erosion to match density — made the other failing plates worse.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-28 packs entry. Registration context: [registration-validation.md](registration-validation.md).

### 2026-08-26 — Subsystem doc pages rot; the index is the trusted entry point
- **Decision:** before trusting an anchor on a subsystem page, check its path against the filesystem. The index is the entry point.
- **Why:** five cited files had never existed (osm.py, water.py, build.py in the city2stl page; terrain.py, projection.py in the geo2stl page — the real module is projections.py). The index was accurate. A wrong pointer costs more than a missing one because it is trusted.
- **Supersedes / superseded by:** the 2026-09-28 reorganization merged those pages into the reference docs and added a link checker.
- **Source:** decisions.md 2026-08-26 entry.

### 2026-08-06 — Plans live in Code/docs, not map2stl/docs/plans [superseded]
- **Decision (then):** plan documents go flat in `Code/docs/` beside its INDEX.
- **Why:** splitting plans across two trees would make the index point outside its own tree.
- **Supersedes / superseded by:** superseded by [2026-09-28 — Durable docs live in map2stl/docs](#2026-09-28--durable-docs-live-in-map2stldocs-with-one-index-and-decisions-per-topic): plans are in `map2stl/docs/plans/`.
- **Source:** decisions.md 2026-08-06 entry.
