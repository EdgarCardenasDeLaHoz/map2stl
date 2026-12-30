# F-ARCH2 — Execution order of the architecture plans

_Written 2026-12-30 from the plan review. Covers F-MODELSDIR, F-DEPS, F-FETCHLAYER, F-UXREVIEW, F-DEMSTORE, F-CACHEPRUNE, F-DEFAULTS, F-CORESPLIT, F-SKYLINEPKG, F-PHOTOLABEL, F-SPLITFILES, F-GLOBALS and F-TESTLAYOUT._

Every batch ends with the full suite, run once in the main thread, never by the agents: `~/.venvs/map2stl/Scripts/python -m pytest` from the repo (worktree) root, never bare `pytest`, plus `tests/e2e` (and `npx vitest run`, `npm run build`, `npm run lint`) for client batches. Agents run only their own touched tests. Two agents at most per batch, on disjoint files. Step numbers refer to each plan's own step table.

| Batch | Agent A | Agent B |
|---|---|---|
| 0 | MODELSDIR; DEPS | FETCHLAYER 1 + 4 |
| 1 | UXREVIEW phase 0 | FETCHLAYER 2–3 |
| 2 | DEMSTORE 1–5 | FETCHLAYER 5–7 |
| 3 | CACHEPRUNE 2–5 | FETCHLAYER 8–13 |
| 4 | DEFAULTS 2–7 (sequential, 4 before 7) | FETCHLAYER 14–18 |
| 5 | DEFAULTS 8 (client) | FETCHLAYER 19–30 |
| 6 | CORESPLIT 0–5 (sequential commits) | — |
| 7 | SKYLINEPKG 1–3, then PHOTOLABEL 1–4 | — |
| 8 | FETCHLAYER 31–35 | SPLITFILES dem.py + projections.py (13, 14, 12) |
| 9 | SPLITFILES city_model.py + city_data.py (9–11, 15–16) | SPLITFILES model-viewer.js + ModelContainer.vue (1–8) |
| 10 | GLOBALS 1–14 (one step at a time) | — |
| 11 | TESTLAYOUT | — |
| 12 | Docs pass for all plans, roadmap rows, `graphify update .` | — |
| 13 | UXREVIEW phases 1–2 (phase 3 by the user) | — |

Notes:
- FETCHLAYER 31–32 (`satellite/scene.py`, `photo_solve.py`) moved from batch 6 to batch 8: they edit files that CORESPLIT and SKYLINEPKG move, so they run after both.
- The e2e gate for client batches (5, 9, 10, 13) is the main thread's run of `tests/e2e`; `pytest.ini` excludes it from default runs. Batches 9 (JS half) and 10 need the UXREVIEW phase 0 baselines from batch 1.
- Batch 5 (DEFAULTS 8) must precede batch 10 (GLOBALS); SPLITFILES JS steps (batch 9) precede GLOBALS.
- After merge, each PC reinstalls in the OneDrive checkout (user step): rerun `scripts/setup-venv.ps1` (DEPS) and `pip install -e .` (new top-level packages `skyline`, `photo_label`). Never reinstall the shared venv from a worktree.
