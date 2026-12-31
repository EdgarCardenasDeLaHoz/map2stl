# F-CACHEPRUNE — Cache cleanup only when asked

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 3, steps 2-6; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: every server start deletes cache entries, so any tool, test harness or SDK script that starts the app against the real cache deletes data (a perf-audit run deleted 43 files). This plan makes the startup prune opt-in, turned on only by the user's own launcher, and adds an explicit prune route with a dry run.

## Evidence

Line numbers drift; resolve each item by symbol.

- `app/server/server.py::_lifespan` runs `_startup_cache_maintenance` in an executor on every start. It calls `app/server/core/dem/dem_store.py::purge_spill_dir` (which F-DEMSTORE deletes, so it is not touched here), then `app/server/core/storage/cache.py::prune_all_caches`, then the OneDrive check. The only off switch is the opt-out `MAP2STL_NO_CACHE_MAINTENANCE` (tested by `tests/test_server/test_startup_cache_maintenance.py`, used by the `map2stl-nocache` launch config and the F-UNIFY capability check). An opt-out fails open: the perf-audit tool did not know to set it.
- `prune_all_caches` runs `::prune_cache` for every namespace in `geo2stl/cache.py::NAMESPACE_TTL` (plus those added by `register_ttl`, e.g. `ndsm` from `city2stl/height/providers/ndsm.py`), then `::prune_upload_dirs`. `prune_cache` deletes more than TTL-expired entries: orphans and `.tmp` files, then the oldest entries until at most `MAX_ENTRIES_PER_NAMESPACE` (200) remain. The count cap deletes fresh data in a busy namespace, so some of the 43 files were probably not expired at all.
- `purge_spill_dir` deletes every `*.npy` in the DEM spill directory, so a second server on the same cache deletes the live server's spilled handles. [F-DEMSTORE](F-DEMSTORE-persistent-dem-handles.md) removes the spill directory and that function altogether, so this plan does not fix it.
- Routes today (`app/server/routers/cache.py`): `GET /api/cache` (status), `DELETE /api/cache` (`::_clear_cache`, wipes the old `CACHE_DIRS` Earth Engine folders), `DELETE /api/cache/region` (`app/server/core/storage/cache.py::clear_bbox_cache`). No route prunes by policy.
- Launchers: `scripts/start.ps1` (the user's start, `uvicorn app.server.server:app`), the SDK's `app/session/_terrain_session/_lifecycle.py` (starts and polls a server), the launch configs in `.claude/launch.json`, and tool scripts.
- `docs/plans/active/F-DATADIR-portable-data-dir.md` plans to complete the TTL table, add a byte ceiling and run the prune on a timer. That timer must follow the rule set here.

## Decision

**Startup prune is opt-in through `MAP2STL_CACHE_PRUNE=1`, which `scripts/start.ps1` sets; a `POST /api/cache/prune` route does the same work on request, with a dry run.**

Why this one:

| Option | Verdict |
|---|---|
| Keep opt-out, document it | Rejected: every new tool must remember the switch; the failure that prompted this plan is exactly a tool that did not |
| Skip when the cache root is not the default | Rejected: the perf-audit pointed at the real cache, and the user sets `MAP2STL_CACHE` to move the real cache out of OneDrive, so "non-default" does not mean "scratch" |
| Opt-in env, set by the user's launcher | Chosen: fails closed. A forgotten switch only lets the cache grow until the next normal start or a manual prune, which is recoverable; a wrong delete is not (OpenTopography is 50 calls per 24 h, Google is metered) |
| Route only, no startup prune | Rejected for now: the user would have to remember to press it; the launcher flag keeps today's behaviour for normal use |

`MAP2STL_NO_CACHE_MAINTENANCE=1` stays and wins over everything (existing configs keep working).

## Steps

| # | Step | Files touched |
|---|---|---|
| 1 | Dropped: F-DEMSTORE deletes `purge_spill_dir` and the spill directory. Numbering kept so the other steps stay stable | none |
| 2 | `_startup_cache_maintenance`: prune only when `MAP2STL_CACHE_PRUNE` is `1`/`true`; `MAP2STL_NO_CACHE_MAINTENANCE=1` still skips everything; log one line saying which way it went and why | `app/server/server.py`, `tests/test_server/test_startup_cache_maintenance.py` |
| 3 | `prune_all_caches(dry_run=False)`: with `dry_run`, `prune_cache` and `prune_upload_dirs` return the counts and bytes they would delete, split by reason (`orphan`, `ttl`, `count_cap`), and delete nothing | `app/server/core/storage/cache.py`, `tests/test_geo2stl/test_cache.py`, `tests/test_server/test_dem_backend_fixes.py` (its `prune_all_caches` test). When not `dry_run`, `prune_cache` keeps returning the integer count it returns today; only the dry run returns the split |
| 4 | `POST /api/cache/prune?dry_run=true` runs `prune_all_caches` in a thread and returns the per-namespace counts; default `dry_run=true`, so a stray call deletes nothing | `app/server/routers/cache.py`, `tests/test_server/test_cache_routes.py` (or the existing cache-route test) |
| 5 | `scripts/start.ps1` sets `$env:MAP2STL_CACHE_PRUNE = '1'` before starting uvicorn | `scripts/start.ps1` |
| 6 | Docs: replace the `MAP2STL_NO_CACHE_MAINTENANCE` line in `docs/index/mesh-pipeline.md`, add both switches and the route to the cache reference page and `docs/INDEX.md`; note in F-DATADIR that its timer obeys `MAP2STL_CACHE_PRUNE` | `docs/index/mesh-pipeline.md`, `docs/INDEX.md`, cache reference page under `docs/reference/`, `docs/plans/active/F-DATADIR-portable-data-dir.md` |

Steps 2–5 run in one agent in order (step 4 needs 3). Batch order: [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md); tests run with `~/.venvs/map2stl/Scripts/python -m pytest` from the worktree root. A Settings button ("Clean up cache", dry-run preview then confirm) is left to F-DATADIR's cache panel, which already plans to show the per-namespace split; it calls the step 4 route.

## Tests

- Startup: no env, prune not called; `MAP2STL_CACHE_PRUNE=1`, called; both set, not called; `MAP2STL_CACHE_PRUNE=0`, not called. Replaces `test_startup_prunes_by_default` and `test_zero_keeps_maintenance_on`.
- Dry run: a temp `CACHE_ROOT` with one expired, one orphan and 201 fresh entries reports 1 / 1 / 1 by reason and deletes nothing; the same call without `dry_run` deletes exactly those.
- Route: `POST /api/cache/prune` with no query deletes nothing; `dry_run=false` deletes.
- Existing `tests/test_geo2stl/test_cache.py` cases for `prune_cache` still pass: the non-dry-run return value is unchanged.

## Risks

- Users who start the server some other way (directly with uvicorn, a desktop build from F-DESKTOP) stop getting automatic pruning; the cache grows until a manual prune. F-DESKTOP's launcher must set the variable; note it there when that plan reaches its launcher step.
- The count cap still deletes fresh data when a prune does run; that is F-DATADIR's byte-ceiling work, not this plan's.

## Acceptance

- Starting the app with no variables (tests, tools, SDK) deletes nothing in the cache.
- `scripts/start.ps1` start prunes as before and logs the counts.
- `POST /api/cache/prune` returns per-namespace counts by reason; only `dry_run=false` deletes.
