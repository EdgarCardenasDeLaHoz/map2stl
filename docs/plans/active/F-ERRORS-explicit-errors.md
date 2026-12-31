# F-ERRORS — Explicit errors instead of swallowed exceptions

_Proposed 2026-12-30 from the design comparison. Status: approved 2026-12-30 (user)._

Scope: 338 broad `except Exception` handlers (no bare `except:` left) decide failure behaviour site by site, and a third of them turn a real fault into a default value that looks like data. This plan classifies every site, gathers the domain errors under one hierarchy mapped to HTTP by one FastAPI handler, fixes the silent-default sites package by package, and adds ruff's blind-except rule with a reasoned baseline so new ones need a justification.

## Evidence

Counted 2026-12-30 over `app geo2stl city2stl tools`, excluding `tests`, `skyline`, `photo_label` (they move in [F-SKYLINEPKG](F-SKYLINEPKG-skyline-own-package.md) / [F-PHOTOLABEL](../done/F-PHOTOLABEL-out-of-city2stl.md) and get their own pass later). Classified by a script reading the handler body (first 12 lines):

| Package | Total | log + default | silent return | pass / continue | silent other | log only | HTTP error | converts | re-raises |
|---|---|---|---|---|---|---|---|---|---|
| `city2stl` | 120 | 49 | 18 | 18 | 17 | 12 | 0 | 4 | 2 |
| `app/server` | 101 | 28 | 7 | 0 | 2 | 17 | 35 | 6 | 6 |
| `geo2stl` | 67 | 30 | 2 | 6 | 8 | 12 | 0 | 5 | 4 |
| `tools` | 43 | 15 | 4 | 10 | 6 | 6 | 0 | 2 | 0 |
| `app/session` | 7 | 1 | 0 | 1 | 3 | 1 | 0 | 1 | 0 |
| **all** | **338** | 123 | 31 | 35 | 36 | 48 | 35 | 18 | 12 |

`ruff check --select BLE001` (ruff 0.17.0 in the venv) reports 405 repo-wide, 250 in the same scope (app/server 62, app/session 6, city2stl 87, geo2stl 37, tools 58): BLE001 skips handlers that re-raise or call `logger.exception`, so it is the narrower, enforceable set.

**Session bugs of this shape** (fixed one by one, pattern still present): export bbox silently `None` after a restart (now `core/dem/dem_store.py::DemGone` → 410); `routers/geocode.py` edge-landmarks 502 (now reported in the body as `unavailable`); Copernicus 403 read as open sea (now a fault, `geo2stl/copernicus_aws.py` module docstring).

**Domain errors today** (33 classes, no common base): `geo2stl`: `net.py::NetworkDisabled`, `::BudgetExceeded`, `copernicus_aws.py::TooManyTiles`, `frame.py::FrameError`/`AntimeridianError`, `hydrology.py::HydroRiversUnavailable`, `idee_mdt.py::OutsideCoverage`, `osm.py::OverpassRemarkError`, `trails.py::TrailsUpstreamError`. `city2stl`: `fetch.py::FetchCancelled`, `::OverpassUpstreamError`, `landmarks.py::LandmarkError`, `height/providers/_survey.py::SurveyError`, `height/satellite/geopose.py::BackendUnavailable`/`GpuUnavailable`. `app/server/core`: `dem_store::DemGone`, `jobs::JobCancelled`, `city_data::CityAreaTooLarge`, `mesh_import::MeshImportError`/`UploadTooLarge`, `photo_solve::UnknownRegion`, `slicer::SlicerError`, `cura_settings::FormulaError`, `tile_store::ConfigUnreadableError`, `benchmark_scores::NeedsPaidFetches`, `skyline_runs::RunCancelled`. Skyline/photo_label add 7 more (`BadRequest`, `NotFound`, `Conflict`, `TilesUnavailable`, `GpuBudgetExceeded`, a second `UnknownRegion`).

**HTTP mapping today:** one handler, `app/server/server.py::_dem_gone` (`DemGone` → 410 `{"error": ...}`); otherwise 55 `core/responses.py::error_response(msg, status)` call sites (56 `error_response(` hits in `app` including its `def`) inside route `try` blocks, same `{"error": msg}` body.

## Decisions

- **One hierarchy in `geo2stl/errors.py`** (libraries must not import `app`): `Map2stlError(Exception)` with class attribute `http_status`, and kinds `InputError` 400, `NotFoundError` 404, `GoneError` 410, `TooLargeError` 413, `UpstreamError` 502, `UnavailableError` 503, `CancelledByUser` 499 (named so it does not shadow `asyncio.CancelledError`). Existing classes are **re-parented by adding a base**, keeping their current one (`class DemGone(LookupError, GoneError)`), so every existing `except LookupError` still catches. No existing class is renamed or moved.
- **`http_status` is set explicitly on every re-parented class**, never inherited through the MRO. Example: `UploadTooLarge(MeshImportError)` with `MeshImportError(ValueError, InputError)` would resolve to 400, not 413, unless `UploadTooLarge.http_status = 413` is written on it. Steps 2–3 assert the status per class.
- **One handler** registered for `Map2stlError`, body `{"error": str(exc), "detail": str(exc), "code": type(exc).__name__}` (field name `code`, not `kind`; `detail` carries the same message for one release so clients that read it keep working, decided 2026-12-30). `_dem_gone` is replaced by it, so the `DemGone` 410 body gains `detail` and `code`.
- **Decided 2026-12-30 (user):** making a silently-swallowed failure visible to users (an error or a note) is intended behaviour, not a regression; each fix gets a test that the failure now surfaces.
- **Documented shape:** the handler owns the behaviour; [F-APICONTRACT](F-APICONTRACT-typed-api.md) step 10 owns the documented `{"error", "code"}` body and extends the handler to `HTTPException` and validation errors.
- **Per-site rule** for a broad except: narrow it to the types the block can actually raise; or let it propagate / raise a domain error; or keep it with `# noqa: BLE001 <reason>` when a default is genuinely correct (advisory checks, best-effort cleanup, optional enrichments). A default that a caller cannot tell from real data is never correct.

## Steps

One agent per step. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; new tests in the [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md) folders. Coordinate with F-LOGGING (written in parallel): a "log + default" site that stays keeps its log call in whatever form F-LOGGING sets.

| # | Step | Files touched |
|---|---|---|
| 1 | **Inventory script.** `scripts/audit_broad_except.py` classifies every handler as in the table and writes `docs/reference/broad-excepts.md` (per package counts, per site `path::function` + class). Test runs it on a fixture file. The test is a repo-wide script guard, so it stays flat in `tests/` and is on [F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md)'s root allow-list | `scripts/audit_broad_except.py` (new), `docs/reference/broad-excepts.md` (new), `tests/test_audit_broad_except.py` (new) |
| 2 | **Hierarchy.** `geo2stl/errors.py` with the kinds above; re-parent the 10 `geo2stl` classes, each with `http_status` written on the class. Test: each class is still an instance of its old base and of `Map2stlError`, and `cls.http_status` equals the expected code per class (a table) | `geo2stl/errors.py` (new), the 8 `geo2stl` modules listed, `tests/test_geo2stl/test_errors.py` (new) |
| 3 | **Re-parent** the 6 `city2stl` and 11 `app/server/core` classes, `http_status` explicit on each (`UploadTooLarge` 413 even though its parent is 400); `JobCancelled` becomes a `CancelledByUser`. `test_errors.py` asserts the status per class | those modules, `test_errors.py` |
| 4 | **Handler.** `app/server/core/errors.py::install_error_handlers(app)` for `Map2stlError` (and `JobCancelled` → 499); `server.py` calls it and drops `_dem_gone`. Body `{"error", "detail", "code"}`, `error` and `detail` the same message (one release, see Decisions). Test: one route per status through `TestClient`; the `DemGone` 410 test asserts the **new** body (`error`, `detail`, `code == "DemGone"`), not the old `{"error"}`-only one. Outside `tests/e2e`, no test asserts on `detail` today (grep 2026-12-30), so no existing assertion needs retargeting | `app/server/core/errors.py` (new), `app/server/server.py`, `tests/test_server/test_error_handlers.py` (new) |
| 5 | **Ruff baseline.** Add `"BLE"` to `ruff.toml` `select`; `ruff check --select BLE001 --add-noqa` on `app geo2stl city2stl`, then append ` reason: unreviewed (F-ERRORS)` to each inserted noqa; `tests/**`, `tools/**`, `skyline/**`, `photo_label/**` in `per-file-ignores` for BLE for now. Commit is mechanical | `ruff.toml`, the files holding the 192 BLE001 sites in `app geo2stl city2stl` (comment-only) |
| 6 | **app/server routes**: the 35 HTTP-error sites and the 55 `error_response` call sites (this step owns all of them; [F-APICONTRACT](F-APICONTRACT-typed-api.md) step 10 touches none) become `raise <Domain>Error` (or stay as `error_response` where the message is route-specific); remove `unreviewed` noqa from each reviewed site | `app/server/routers/*.py` (one agent per 4–5 routers: 6a regions/auth/settings/usage, 6b export/print/jobs, 6c cities/layers/_terrain, 6d photo/plate/registration, 6e the rest) |
| 7 | **app/server core silent sites** (7 silent return, 2 silent other, 28 log + default): narrow or raise; each change gets a test that the failure now surfaces | `app/server/core/**` by subpackage (7a `dem/`, 7b `city/`, 7c `export/`, 7d `storage/` + `registration/` + root) |
| 8 | **geo2stl** (67 sites): fetchers raise `UpstreamError`/`UnavailableError` instead of returning `None`/zeros; callers that wanted a default catch the typed error explicitly | `geo2stl/*.py`, one agent per 3–4 modules (hydrology, sat2stl, trails, dem/* first: most sites) |
| 9 | **city2stl** (120 sites): same rule; `fetch.py` (9 BLE001), `osm_raster.py` (7), `registration/street_place.py` (8) first | `city2stl/**`, one agent per area |
| 10 | **app/session** (7) and **tools** (43): session raises; tools may keep reasoned noqa (scripts, best effort); drop the `tools/**` BLE ignore | `app/session/**`, `tools/**`, `ruff.toml` |
| 11 | **Skyline / photo_label pass** with the same steps after their packages settle; drop their ignores | `skyline/**`, `photo_label/**`, `ruff.toml` |
| 12 | **Docs.** Error section in `docs/reference/api.md` (status table, body shape); `docs/INDEX.md` row; regenerate `broad-excepts.md` | those docs |

## Tests

- Every step: touched modules' tests plus `ruff check .` (BLE enabled from step 5).
- Steps 7–10: each converted site gets one test that injects the failure (monkeypatched fetch raising) and asserts the typed error or HTTP status, not a default.
- Step 4: the OpenAPI snapshot ([F-APICONTRACT](F-APICONTRACT-typed-api.md)) is unaffected (handlers are not in the schema). One release later `detail` is dropped (roadmap row).

## Risks

- **Surfacing failures changes behaviour users relied on** (a region that "worked" with a zero-filled layer now errors). Each step's commit message lists every site whose failure is now visible; the client shows the `error` text it already shows for `error_response`.
- **Re-parenting with multiple inheritance**: `GoneError` etc. carry no `__init__`, so layout conflicts cannot arise; but `http_status` *can* resolve to the wrong parent through the MRO, hence it is written on every class and asserted per class (steps 2–3); `isinstance` is tested both ways.
- **Background jobs** catch broadly to record `job.error`; those stay (`noqa: BLE001 job boundary`), they are the right place for a catch-all.
- **The noqa baseline goes stale** if steps stall: `scripts/audit_broad_except.py` reports the count of `unreviewed` noqa; the roadmap row tracks it to zero.

## Acceptance

- `geo2stl/errors.py` hierarchy; every domain error class has a `Map2stlError` base; one handler in `server.py`.
- `ruff check .` passes with BLE enabled; zero `unreviewed (F-ERRORS)` noqa in `app geo2stl city2stl`.
- No silent-return / silent-other site left in `app/server` and `geo2stl` without a reasoned noqa; inventory doc regenerated.

## Progress (2026-12-31)

- Done: 1 (inventory script, `docs/reference/broad-excepts.md`), 2–3 (hierarchy, 33 classes re-parented, status per class tested), 4 (handler), 5 (ruff `BLE`, baseline noqa), 8 (`geo2stl`), 9 outside `city2stl/height/`, 10 (`app/session`, `tools`, `app/server/server.py`), 12 (docs, decision entry).
- Open: 6 and 7 (`app/server` routers and core silent sites; the `unreviewed (F-ERRORS)` markers still left under `app/server`), 9 for `city2stl/height/**`, 11 (`skyline`, `photo_label`; drop their BLE ignores). Regenerate the inventory (`scripts/audit_broad_except.py --write`) after each.
- The plan moves to `done/` when no `unreviewed (F-ERRORS)` marker is left.
