# F-ARCH2 — Execution order of the architecture plans

_Written 2026-12-30 from the plan review; batches 0–11b and 19–22 done by 2026-12-31 (✓ in the Status column). Covers F-MODELSDIR, F-DEPS, F-FETCHLAYER, F-UXREVIEW, F-DEMSTORE, F-CACHEPRUNE, F-DEFAULTS, F-CORESPLIT, F-SKYLINEPKG, F-PHOTOLABEL, F-SPLITFILES, F-GLOBALS, F-TESTLAYOUT, F-IMPORTS, F-CACHEREG, F-TASKS, F-PREVIEWREUSE and F-VUEMIGRATE._

Every batch ends with the full suite, run once in the main thread, never by the agents: `~/.venvs/map2stl/Scripts/python -m pytest` from the repo (worktree) root, never bare `pytest`, plus `tests/e2e` (and `npx vitest run`, `npm run build`, `npm run lint`) for client batches. Agents run only their own touched tests. Two agents at most per batch, on disjoint files. Step numbers refer to each plan's own step table.

| Batch | Agent A | Agent B | Status |
|---|---|---|---|
| 0 | MODELSDIR; DEPS | FETCHLAYER 1 + 4 | ✓ done 2026-12-31 |
| 1 | UXREVIEW phase 0 | FETCHLAYER 2–3 | ✓ done 2026-12-31 |
| 2 | DEMSTORE 1–5 | FETCHLAYER 5–7 | ✓ done 2026-12-31 |
| 3 | CACHEPRUNE 2–5 | FETCHLAYER 8–13 | ✓ done 2026-12-31 |
| 4 | DEFAULTS 2–7 (sequential, 4 before 7) | FETCHLAYER 14–18 | ✓ done 2026-12-31 |
| 5 | DEFAULTS 8 (client) | FETCHLAYER 19–30 | ✓ done 2026-12-31 |
| 6 | CORESPLIT 7, then 0–5 (sequential commits) | — | ✓ done 2026-12-31 |
| 7 | SKYLINEPKG 1–3, then PHOTOLABEL 1–4 | — | ✓ done 2026-12-31 |
| 8 | FETCHLAYER 31–35 | SPLITFILES dem.py + projections.py (13, 14, 12) | ✓ done 2026-12-31 |
| 9 | SPLITFILES city_model.py + city_data.py (9–11, 15–16) | SPLITFILES model-viewer.js + ModelContainer.vue (1–8) | ✓ done 2026-12-31 |
| 9a | IMPORTS 0b (cut the `app.server` chain from the SDK), then IMPORTS 1 (after the user installs import-linter, IMPORTS 0), one agent in sequence | — | ✓ done 2026-12-31 |
| 9b | IMPORTS 2a (city2stl / app / tools owners; shares `_roof_ml.py` and `height/train.py` with 0b, so it runs after it) | — | ✓ done 2026-12-31 |
| 10 | GLOBALS 1–14 (one step at a time) | IMPORTS 2b (skyline / photo_label owners), then 3 (numpy2stl repo, pushed), then 4: one agent chain, sequential | ✓ done 2026-12-31 |
| 11 | TESTLAYOUT | — | ✓ done 2026-12-31 |
| 11a | IMPORTS 5 | — | ✓ done 2026-12-31 |
| 11b | IMPORTS 6 (`app/`; tests only in `tests/test_server/`, `tests/test_session/`) | IMPORTS 7 (`city2stl/`, `geo2stl/`, `tools/`; tests only in `tests/test_city2stl/`, `tests/test_geo2stl/`, `tests/test_tools/`) | ✓ done 2026-12-31 |
| 12 | Docs pass for all plans, roadmap rows, `graphify update .` | IMPORTS 8 | ✓ done 2026-12-31 |
| 13 | UXREVIEW phases 1–2 (phase 3 by the user) | — | |
| 14 | CACHEREG 1–2 | TASKS 1–3 | |
| 15 | CACHEREG 3–4 | PREVIEWREUSE 1 (writes `scripts/perf/export_reuse_timing.py`, not `tools/`); then PREVIEWREUSE 2 (decision from the numbers) in the main thread | |
| 16 | CACHEREG 5 | PREVIEWREUSE 3–4, only those step 2 approved | |
| 17 | CACHEREG 6, then PREVIEWREUSE 5 (both edit `docs/INDEX.md`) | TASKS 4–5 | |
| 18 | TASKS 6–7 | — | |
| 19 | VUEMIGRATE 0–1 (VUEMIGRATE 0's `npm install --save-dev @vue/test-utils happy-dom` is a main-thread step in the worktree on `arch-improvements`, run before the agent starts) | — | ✓ done 2026-12-31 |
| 20 | VUEMIGRATE 2 | — | ✓ done 2026-12-31 |
| 21 | VUEMIGRATE 3–4 | — | ✓ done 2026-12-31 |
| 22 | VUEMIGRATE 5; roadmap stubs for its later phases | — | ✓ done 2026-12-31 |
| 23 | LOGGING 1–2 (cites symbol names as renamed by IMPORTS 2a, e.g. `osm_water.layer`) | DEMSOURCES 1 | |
| 24 | LOGGING 3–4 | DEMSOURCES 2 | |
| 25 | PYRIGHT 0 (main thread: approved `npm install` of pyright in the worktree on `arch-improvements`), then PYRIGHT 1 | DEMSOURCES 3 | |
| 26 | DEMSOURCES 4 (`app/` routes, SDK), then 4a (stale stored id opens with the default; regions router and SDK `_regions.py`) | — | |
| 27 | DEMSOURCES 5 (docs) | — | |
| 28 | APICONTRACT 0 (main thread: `npm install -D openapi-typescript` in the worktree on `arch-improvements`), then APICONTRACT 1 | CONFIG 0 (decided: stdlib dataclasses), then CONFIG 1 | |
| 29 | APICONTRACT 1a–1b (hygiene, path params) | CONFIG 2–3 | |
| 30 | APICONTRACT 2 (settings) | CONFIG 4 (`geo2stl`) | |
| 31 | APICONTRACT 3 (regions) | CONFIG 5 (`city2stl`) | |
| 32 | APICONTRACT 4 (export, jobs) | CONFIG 6 (app core) | |
| 33 | APICONTRACT 5 (terrain DEM, GET/POST split) | CONFIG 7 (routers, `server.py`) | |
| 34 | CONFIG 8a (server tests migrate) | CONFIG 8b (library tests migrate); own batch, 19 test files | |
| 34a | APICONTRACT 6 (TS generation) | CONFIG 9–10 | |
| 35 | APICONTRACT 7 (Vue stores) | BBOX 1–2 | |
| 36 | APICONTRACT 8 (SDK) | BBOX 3 | |
| 37 | APICONTRACT 9a | BBOX 4 | |
| 38 | APICONTRACT 9b | BBOX 5 | |
| 39 | APICONTRACT 9c | BBOX 6 | |
| 40 | APICONTRACT 9e | BBOX 7 | |
| 41 | APICONTRACT 9d | BBOX 8–10 | |
| 42 | APICONTRACT 9f | — | |
| 43 | ERRORS 1–2 | — | ✓ done 2026-12-31 |
| 44 | ERRORS 3–4 | — | ✓ done 2026-12-31 |
| 45 | APICONTRACT 10 (error shape, after ERRORS 4; restricted to `error_response`'s body, the handlers and the client/SDK parsers, so it does not wait for ERRORS 6), then 11 (docs) | — | |
| 45a | APICONTRACT 10a (one job API; added 2026-12-31) | — | |
| 45b | APICONTRACT 10b (HTTP method semantics; added 2026-12-31), then APICONTRACT 11 (docs) | — | |
| 46 | ERRORS 5 (ruff baseline, mechanical, alone) | — | ✓ done 2026-12-31 |
| 47 | ERRORS 6a | ERRORS 7a | ✓ done 2026-12-31 |
| 48 | ERRORS 6b | ERRORS 7b | ✓ done 2026-12-31 |
| 49 | ERRORS 6c | ERRORS 7c | ✓ done 2026-12-31 |
| 50 | ERRORS 6d | ERRORS 7d | ✓ done 2026-12-31 |
| 51 | ERRORS 6e | ERRORS 8 (`geo2stl`, one module group per agent; repeat the batch until done) | ✓ done 2026-12-31 |
| 52 | ERRORS 9 (`city2stl`, one area per agent, two at a time; repeat until done) | — | ✓ done 2026-12-31 |
| 53 | ERRORS 10 | — | ✓ done 2026-12-31 |
| 54 | ERRORS 11, then 12 | — | ✓ done 2026-12-31 |
| 55 | PYRIGHT 2 (`geo2stl`) | — | |
| 56 | PYRIGHT 3 (pre-push) | — | |
| 57 | PYRIGHT 4 (`city2stl`) | — | |
| 58 | PYRIGHT 5 (`app`) | — | |
| 59 | PYRIGHT 6 (tighten, docs) | — | |

Notes:
- FETCHLAYER 31–32 (`satellite/scene.py`, `photo_solve.py`) moved from batch 6 to batch 8: they edit files that CORESPLIT and SKYLINEPKG move, so they run after both.
- The e2e gate for client batches (5, 9, 10, 13) is the main thread's run of `tests/e2e`; `pytest.ini` excludes it from default runs. Batches 9 (JS half) and 10 need the UXREVIEW phase 0 baselines from batch 1.
- Batch 5 (DEFAULTS 8) must precede batch 10 (GLOBALS); SPLITFILES JS steps (batch 9) precede GLOBALS.
- After merge, each PC reinstalls in the OneDrive checkout (user step): rerun `scripts/setup-venv.ps1` (DEPS) and `pip install -e .` (new top-level packages `skyline`, `photo_label`). Never reinstall the shared venv from a worktree.
- **npm installs** (decided 2026-12-30): pyright (PYRIGHT 0, batch 25), `openapi-typescript` (APICONTRACT 0, batch 28) and `@vue/test-utils` + `happy-dom` (VUEMIGRATE 0, batch 19) are all installed by the main thread in the worktree on branch `arch-improvements`, so `package.json` and `package-lock.json` change on the branch. The OneDrive checkout gets them by pull plus `npm install` (user step on each PC). No agent runs an install, and there is no merge-ordering constraint on them.
- F-IMPORTS 1 needs F-CORESPLIT 7 (batch 6), F-PHOTOLABEL 4 (batch 7) and IMPORTS 0b landed, so its contracts need no `ignore_imports` (0b removes the indirect `tools` -> `app.session` -> `app.server` chain; contract 6 would otherwise fail); the main thread runs `lint-imports` with the full suite from batch 9a on. IMPORTS 0 (non-editable `pip install` of import-linter into the shared venv) is a user-approved main-thread step before batch 9a. IMPORTS 2a and 2b are sequential (9b, then 10): both edit `tests/test_import_rules.py` and the `tools/` importers.
- F-IMPORTS 2 and 4 run after the package moves (batches 6–9) so renames hit final paths; 3 is a commit in `../numpy2stl`, pushed before 4. IMPORTS 5–7 run after SPLITFILES (batches 8–9) and TESTLAYOUT (batch 11) so the audit sees the split files and the new test lands in its final folder. Tools import only `app.paths` and `app.session`, which CORESPLIT does not move, so no tools work has to precede batch 6.
- Batches 14–22 (added 2026-12-30) run after everything above, so they cite final paths: CORESPLIT (batch 6) moved `cache`, `region_tags`, `export`; SPLITFILES (batches 8–9) split `city_model.py` and `model-viewer.js`; TESTLAYOUT (batch 11) set the test folders. Order constraints: CACHEREG after CACHEPRUNE (3) and DEMSTORE (2); TASKS after CORESPLIT, and TASKS 6 after GLOBALS 11 and the SPLITFILES JS steps; PREVIEWREUSE after the SPLITFILES `city_model.py` split (9); VUEMIGRATE after GLOBALS (10) and with the UXREVIEW baselines, and after TASKS 5–6 (both edit Vue pages and export modules). PREVIEWREUSE 3 adds a row to `geo2stl/cache_registry.py`, which CACHEREG finishes in batch 14.
- VUEMIGRATE steps share importers, so they run one agent at a time; client batches 17–22 need the main thread's `tests/e2e` run including `test_visual.py` and `test_a11y.py`.
- Batches 23–27 (added 2026-12-30, F-LOGGING, F-DEMSOURCES) run after batch 22 and cite final paths. DEMSOURCES after SPLITFILES 13–14 (batch 8: `geo2stl/dem_sources.py`, `dem_h5.py`), DEFAULTS 2–8 (batches 4–5: `app/defaults.py`, `/api/terrain/sources` default) and CACHEREG (14–17: its adapters' `cache_namespace` must be declared in `cache_registry.CACHES`). LOGGING after CORESPLIT (6, moves `height/train.py`), SKYLINEPKG/PHOTOLABEL (7, its ruff per-file ignores name their final paths).
- PYRIGHT 0–1 (batch 25) install and measure; PYRIGHT 2–6 (batches 55–59) run last because baselines key on repo-relative file paths, so every file move and the edits of APICONTRACT, CONFIG, BBOX and ERRORS land first. PYRIGHT 2 also needs DEMSOURCES 3 done.
- Batches 28–54 (added 2026-12-30, F-APICONTRACT, F-CONFIG, F-BBOX, F-ERRORS) run after batch 25 and cite final paths. Order constraints: APICONTRACT 2 after DEFAULTS 2–8 (field defaults come from `app/defaults.py`) and 7 after VUEMIGRATE (22); APICONTRACT 10 after ERRORS 4 (it extends that handler module); CONFIG after CORESPLIT (6) and SKYLINEPKG (7); BBOX 1–2 after CONFIG 4 (both edit `geo2stl/cache.py`), BBOX 3 after APICONTRACT 2 (both edit `app/server/schemas.py`), BBOX 6 not beside APICONTRACT 9d (both edit `routers/composite.py`); ERRORS after LOGGING (23–24, same handlers), after APICONTRACT 9 (route files) and after CONFIG 7 (`server.py`); ERRORS 5 runs alone because its noqa comments touch ~190 sites across packages. CONFIG replaces F-DATADIR step 3 (decided 2026-12-30). CONFIG 4 needs `geo2stl/dem_h5.py` (SPLITFILES 14, batch 8). CONFIG 8 runs in its own batch (34), as two agents on disjoint test files. APICONTRACT 10 changes only `error_response`'s body, the handlers and the client/SDK parsers; ERRORS 6 owns the 55 router call sites, so the two do not conflict in either order.
