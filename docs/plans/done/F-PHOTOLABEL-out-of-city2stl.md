# F-PHOTOLABEL — Move photo_label out of city2stl

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 7, steps 1-5; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: move the photo-labelling library `city2stl/photo_label/` (19 files, ~4.8k lines) to a
top-level package `photo_label/`, so `city2stl` keeps only code on the export path; the
standalone tool `tools/photo_label/` stays a tool that imports it. Behaviour, routes and the
Photo solve page do not change.

## Evidence

- **Two halves today.** `city2stl/photo_label/` is the library (F-UNIFY Phase 3 moved it out
  of the tool): `regions`, `photos`, `paths`, `solve`, `register`, `register_model`,
  `auto_pose`, `depth`, `mask_heights`, `seeds`, `screening`, ... `tools/photo_label/` (26
  files) is the HTTP layer: `server.py`, `terrain_solve.py`, `tiles.py`, `index.html`,
  `regions.json`, 21 `static/` files, and `auto_pose.py`, a `sys.modules` shim to
  `city2stl.photo_label.auto_pose`. Only basename shared: `auto_pose.py`.
- **Importers of `city2stl.photo_label`:** `app/server/core/registration/photo_solve.py` (6 submodules,
  module level); `tools/photo_label/server.py`, `tiles.py`, `auto_pose.py`; 15 test files;
  inside the package 4 files use the absolute path (`mask_heights`, `register_model`,
  `roofwall`, `seeds`). `city2stl/panorama_heights.py` names it only in a docstring. No
  router imports it directly (`routers/photo.py` goes through `photo_solve`).
- **What photo_label imports from city2stl:** `city2stl.skyline` (10 files: `camera_solver`,
  `photo_view`, `pano_camera`, `depth_estimation`, `_pano.roof_fit`,
  `_core.segmentation`), `city2stl.resources` (5), `city2stl.heights` (2),
  `city2stl.city_model` (2), `city2stl.height.satellite[.readings]` (2), and
  `geo2stl.cache` (`paths.py`). Skyline does not import photo_label (comments only), so the
  edge is one-way: photo_label -> skyline -> city2stl.
- **Depth-sensitive paths:** `paths.py` (`REPO_ROOT = HERE.parents[1]`, `TOOL_DIR`,
  `ANNOTATIONS` and `SKYLINE_REPORTS` built as `REPO_ROOT / "city2stl" / "skyline" / ...`),
  `mask_heights.py` and `register_model.py` (`parents[2]`).
- **city2stl modules that import skyline** (all lazy): `cadastre_towers.py` and
  `height/satellite/readings.py` import `skyline._core.tiers` (`SAT_MIN_M`, `agree`; `tiers.py`
  is stdlib-only); `panorama_heights.py` imports `skyline.report_index.read_sidecar`.
  `panorama_heights` is on the export path (`core/city/city_data.py`, `city_model_task.py`,
  `preflight.py`, `routers/cities.py`, `composite.py`). These read skyline's published
  outputs (report JSON, tier rules); they are a real city2stl -> skyline edge.
- **Gap in F-SKYLINEPKG's rewrite.** Seven sites reach the skyline folder by path joins,
  which a `city2stl/skyline` text rewrite misses: `city2stl/cadastre_towers.py::_SKYLINE_RUNS`,
  `city2stl/panorama_heights.py::reports_root` and the annotations root (lines 94, 103,
  `Path(__file__).parent / "skyline"`), `city2stl/photo_label/paths.py::ANNOTATIONS`,
  `::SKYLINE_REPORTS`, `app/server/routers/reports.py::_SKYLINE_RUNS`,
  `tools/eval/score_export_heights.py::TRUTH_DEFAULT`.
- **Docs:** 14 live docs, 34 mentions (`docs/index/photo-label.md`, `docs/index/skyline.md`,
  `docs/INDEX.md`, `docs/decisions/{architecture,building-heights,repo-tooling-docs}.md`,
  `docs/issues.md`, `docs/proposals.md`, `docs/plans/README.md`, 5 active plans).
  `pyproject.toml`, `.gitignore`, `Makefile` do not name it.

## Decisions

- **Target: top-level `photo_label/`** beside `skyline/`, not `tools/photo_label/`. The app
  imports it (`photo_solve.py`), and `tools/` is not an installed package; a library under
  `tools/` would make the app depend on a tool. `tools/photo_label/` keeps the HTTP server
  and the static UI. Add `"photo_label*"` to `[tool.setuptools.packages.find] include`.
- **Delete the `tools/photo_label/auto_pose.py` shim**: no `import auto_pose` remains (the
  library uses `from .auto_pose`); step 1 confirms.
- **Not in the skyline commit, but the next one.** Same-commit would mean one 186-file
  rename touching the same importers twice and one bisect step for two decisions. Instead
  land F-SKYLINEPKG, then this plan immediately, before any other branch merges: the
  photo_label rewrite then only changes `city2stl.photo_label` to `photo_label`, since its
  skyline imports were already rewritten. If the skyline move slips, this plan can land
  first at no extra cost (its skyline imports are rewritten by F-SKYLINEPKG either way).
- **Invert the small city2stl -> skyline edges, as a follow-up step.** Move `tiers.py`'s
  agreement primitives (`agree`, `agree_tol`, `agree_band`, `SAT_MIN_M`, the band table) to
  `city2stl/height/agreement.py`, re-imported by `skyline._core.tiers`; move
  `read_sidecar` (report-format reader) next to `panorama_heights`. Then city2stl imports
  nothing from skyline and the export path does not load skyline code. Report and run paths
  become one helper (`skyline_root()`), used by all seven path sites.

## Steps

1. **Preflight (read-only).** Confirm no `import auto_pose`/`tools.photo_label.auto_pose`
   caller; branch check (`git log arch-improvements..<branch> -- city2stl/photo_label`); test
   baseline for the 17 photo-label tests and `tests/test_photo_label/test_photo_solve_router.py`. Files: none.
2. **Fix paths in place.** Replace `parents[n]` in `paths.py`, `mask_heights.py`,
   `register_model.py` with the upward project-root search F-SKYLINEPKG step 2 exports;
   build `ANNOTATIONS`/`SKYLINE_REPORTS` from a skyline-root helper. Do the same for the
   other five path sites listed in Evidence (fold into F-SKYLINEPKG step 2 if it has not
   run). Files: `city2stl/photo_label/{paths,mask_heights,register_model}.py`,
   `city2stl/{cadastre_towers,panorama_heights}.py`, `app/server/routers/reports.py`,
   `tools/eval/score_export_heights.py`.
3. **The move, one commit.** `git mv city2stl/photo_label photo_label`; rewrite
   `city2stl.photo_label` to `photo_label` in all `*.py`; delete the shim; add the package to
   `pyproject.toml` (no reinstall from a worktree; see Risks). Files: `photo_label/**`,
   `app/server/core/registration/photo_solve.py`, `tools/photo_label/{server,tiles}.py`, 15 test files,
   `pyproject.toml`.
4. **Invert the edges.** `city2stl/height/agreement.py` from `tiers.py`; `read_sidecar` to
   city2stl; update `cadastre_towers.py`, `height/satellite/readings.py`,
   `panorama_heights.py`, `skyline/_core/tiers.py`, `skyline/report_index.py`. If
   `read_sidecar` leaves `report_index`, keep a re-export there (its other callers keep
   working); if it does not stay importable from there, also update its callers
   `app/server/core/city/skyline_runs.py`, `app/server/routers/reports.py` and
   `skyline/scripts/build_landing_page.py`. Files: those.
5. **Docs.** `docs/reference/packages.md` (new entry; edges: photo_label -> skyline ->
   city2stl, none back), `docs/index/photo-label.md`, `docs/INDEX.md`, the live docs listed in
   Evidence; leave `plans/done`, `history`, `archive`. Then `graphify update .`.

## Tests

- After step 2: photo-label tests, `test_panorama_heights.py`, `test_reports_router.py`,
  `test_score_export_heights.py` at the old path.
- After step 3: same set, `test_photo_solve_router.py`, the Photo solve page loads, the
  standalone `python tools/photo_label/server.py` starts; full suite once in the main thread.
- After step 4: a test asserts `import city2stl.panorama_heights, city2stl.cadastre_towers`
  leaves no `skyline*` key in `sys.modules`.

## Risks

- **Tests patch by string** (`"city2stl.photo_label.<mod>.<attr>"`); the rewrite covers them,
  but a missed one patches a dead name silently. Grep for the old path must return nothing.
- **Stage cache** in skyline hashes source bytes; step 4 edits `tiers.py`, so the next
  skyline run recomputes cached stages once.
- **`tests/` layout:** F-TESTLAYOUT places these tests in `tests/test_photo_label/`; run it after.
- **Reinstall per PC.** `pyproject.toml` lists packages statically (`MAPPING` of the editable finder), so after merge each venv on each PC needs `pip install -e .` once in the OneDrive checkout (user step). In a worktree, `photo_label` imports from the working directory when tests run as `~/.venvs/map2stl/Scripts/python -m pytest` from the root; do not reinstall the shared venv from a worktree.
- **Order.** Runs immediately after F-SKYLINEPKG in the same batch, never in parallel ([F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md)). `reload editable` in step 3 is the user step above, not run by the agent.

## Acceptance

- `photo_label/` is a top-level package with history; `city2stl/photo_label/` is gone;
  no code names `city2stl.photo_label`; `city2stl` imports nothing from `skyline` or
  `photo_label`; tests, the Photo solve page and the standalone tool work.
