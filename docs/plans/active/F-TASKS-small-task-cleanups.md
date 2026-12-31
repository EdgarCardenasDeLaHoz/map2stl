# F-TASKS — One task registry, and pushed job progress

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user)._

Scope: the ski-run detection task keeps its own `_TASKS` dict (no cleanup, no cancel) instead of the shared `JobRegistry`, and every long job's progress reaches the client by polling at 500–1500 ms. This plan moves the detection task onto `app/server/core/jobs.py` and adds a server-sent-events stream per job, keeping polling as the fallback.

## Evidence

Traced 2026-12-30. Paths are post-[F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md) where it moves a file: `region_tags` goes to `app/server/core/storage/region_tags.py`; `jobs.py` stays at the core root.

- **`app/server/core/jobs.py`**: daemon threads, no asyncio. `::Job` (dataclass: `task_id`, `params`, `status`, `progress` 0–100, `message`, `error`, `result`, `created`, `finished`, `updated`, `cancel_event`, RLock) with `update`, `finish`, `cancel`, `check_cancel`, `snapshot()` → `{task_id, status, progress, message, error, alive, elapsed_s, idle_s}`. `::JobRegistry(kind, ttl=300, on_sweep=None)`: `start(make, work, *, join_identical=None)`, `get`, `pop`, `add`, `cancel`, `sweep()` (only from `start`). `::find(task_id)` searches every registry.
- **The one ad-hoc store:** `region_tags.py::_TASKS` + `_LOCK`. `::start_detect_ski` returns a running task's id or starts `threading.Thread(target=_run)`; status dict `{task_id, status: running/done/error, checked, total, found, skipped, message, error}`; no `progress`, no cancel, **never cleaned up**. Routes `routers/regions.py::detect_ski` (POST `/api/regions/detect-ski`) and `::detect_ski_status` (GET `/api/regions/detect-ski/status/{id}`, 404 unknown). Client `vue/components/layout/MainHeader.vue::pollDetectSki` (1500 ms). Tests `tests/test_server/test_region_tags.py` (polling helper, `test_detection`, `test_existing_ski_counts_without_query`, `test_status_shape_and_unknown`).
- **Registries already on `JobRegistry`:** `city_fetch_tasks::_registry`, `export_tasks::_registry`, `plate_align::jobs`, `plate_registration::_registry`, `routers/benchmark.py::_jobs`, `routers/photo.py::_jobs`, `routers/print.py::_registry`, `routers/skyline.py::_jobs`. Generic routes: `routers/jobs.py::job_status` (GET `/api/jobs/{id}`), `::job_cancel`.
- **Polling loops (11):**

| path::function | URL | Interval |
|---|---|---|
| `modules/export/export-handlers.js::_pollTask` | `/api/export/status/{id}` | 500 ms, stall watch `export-poll.js::createStallWatch` |
| `modules/export/model-viewer.js::_runFullModel` | `/api/export/status/{id}` | 1000 ms |
| `modules/layers/city-fetch.js::runCityFetch` | `/api/cities/status/{id}` | 750 ms |
| `vue/components/views/model/PrintCards.vue` / `useSlice.ts` slice loop (post-[F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md) step 7; `ModelContainer.vue` today) | `/api/print/status/{id}` | 1000 ms |
| `MainHeader.vue::pollDetectSki` | `/api/regions/detect-ski/status/{id}` | 1500 ms |
| `BenchmarkPage.vue::poll` | `/api/jobs/{id}` | 500 ms |
| `HeightsPage.vue::poll` | `/api/skyline/runs/{id}` | 500 ms |
| `PhotoSolvePage.vue::runJob` / `::pollScreen` | `/api/photo/jobs/{id}`, `/api/photo/regions/{r}/screen` | 800 / 900 ms |
| `PlateAlignPage.vue::pollJob` / `::pollAuto` | `/api/plate/jobs/{id}`, `/api/registration/plate/status/{id}` | 700 / 800 ms |

- **No SSE anywhere** (no `EventSource`, `StreamingResponse`, `text/event-stream` in `app/`). `sse-starlette` is not installed and not declared. Installed FastAPI 0.135.1 ships `fastapi/sse.py` (`EventSourceResponse`, `ServerSentEvent`), so SSE needs no new dependency; plain `StreamingResponse` with `text/event-stream` also works.
- `modules/core/usage-log.js` `POLLING` regex keeps `/status` requests out of the usage log; an SSE URL must match it too.

## Decision

- **SSE through Starlette's plain `StreamingResponse`** (`media_type="text/event-stream"`), formatted by a 10-line helper. Not `sse-starlette` (new dependency). FastAPI's built-in `fastapi.sse` is acceptable if the agent finds it simpler, since it is already installed and pinned (`fastapi>=0.135`); the helper keeps the route independent of it.
- **One generic stream** `GET /api/jobs/{id}/events` over `jobs.find`, not one per kind. Payload = the existing kind-specific status body (so clients parse one shape for both transports).
- **Polling stays** as the fallback: the client opens `EventSource`; on `error` before the first event, or when `EventSource` is missing, it falls back to the existing loop unchanged.

## Steps

One agent per step. Test paths are pre-[F-TESTLAYOUT](../done/F-TESTLAYOUT-tests-mirror-packages.md); new tests go in the mirrored folder once it has landed. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; client steps also `npx vitest run`, `npm run build`, `npm run lint`.

| # | Step | Files touched |
|---|---|---|
| 1 | **Detection on `JobRegistry`.** `region_tags` gets `_registry = JobRegistry("ski-detect", ttl=900)`; `start_detect_ski` uses `start(..., join_identical=...)` so a second click returns the running id as today; counts (`checked`, `total`, `found`, `skipped`) go in `job.result` and `progress = checked*100//total`; the loop calls `check_cancel()` per region. `get_status` returns today's shape plus `progress` and `alive`. Delete `_TASKS`/`_LOCK`. `/api/jobs/{id}` and `/api/jobs/{id}/cancel` now cover it | `app/server/core/storage/region_tags.py`, `app/server/routers/regions.py`, `tests/test_server/test_region_tags.py` |
| 2 | **Change notification in `Job`.** Add a `threading.Condition` (or a version counter + `Event`) bumped by `update`, `finish`, `cancel`; `Job.wait_change(since, timeout) -> version`. No behaviour change for pollers | `app/server/core/jobs.py`, `tests/test_server/test_jobs.py` |
| 3 | **SSE route.** `GET /api/jobs/{id}/events`: async generator that awaits `wait_change` in `run_in_threadpool` (timeout 15 s → `: keepalive` comment), sends `event: status` with `job.snapshot()` (the subclasses `export_tasks`, `print`, `skyline_runs` already override `snapshot`) plus, via a per-kind `status_body(kind, job)` table, the extra fields the routers add today: export `get_task_status` (`export_tasks.py`, used by `routers/export.py`), `routers/benchmark.py` and `routers/skyline.py` (`task_id`, skyline also `result`), `routers/photo.py` and `core/registration/plate_align.py` (`result` once done, the latter through `_finite`), `routers/jobs.py` (`kind`). Cities, registration and print return `task.snapshot()` unchanged, ends after a terminal state; 404 for unknown id; stops when the client disconnects (`request.is_disconnected()`). Headers `Cache-Control: no-cache`, `X-Accel-Buffering: no` | `app/server/routers/jobs.py`, `app/server/core/jobs.py` (helper `format_sse`), `tests/test_job_events.py` (new) |
| 4 | **Client helper.** `modules/core/job-stream.js::watchJob(id, {onStatus, fallbackPoll})`: `EventSource('/api/jobs/'+id+'/events')`; falls back to `fallbackPoll()` on early error or no `EventSource`; returns a `close()`. Add `/events` to `usage-log.js` `POLLING`. Vitest with a fake `EventSource` | `app/client/static/js/modules/core/job-stream.js` (new), `modules/core/usage-log.js`, `tests/js/job-stream.test.js` (new) |
| 5 | **Adopt in the Vue pages** (they are already components): `MainHeader.vue`, `BenchmarkPage.vue`, `HeightsPage.vue`, `PhotoSolvePage.vue::runJob`, `PlateAlignPage.vue` (both), and the slice loop, which after SPLITFILES 7 lives in `views/model/PrintCards.vue` + `useSlice.ts` (not `ModelContainer.vue`; this step runs after SPLITFILES, batch 9). Each keeps its loop as the fallback callback | those `.vue` files (`PrintCards.vue`, `useSlice.ts` for the slice loop), their vitest files |
| 6 | **Adopt in legacy export and city fetch**: `export-handlers.js::_pollTask` (keep the stall watch on the stream too), `model-viewer.js::_runFullModel`, `city-fetch.js::runCityFetch`. Runs after [F-GLOBALS](../done/F-GLOBALS-client-module-wiring.md) step 11 and [F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md) steps 1–4 (model-viewer split) so the edit lands in the final files | `modules/export/export-handlers.js`, `modules/export/viewer/*.js` (post-split), `modules/layers/city-fetch.js`, their vitest files |
| 7 | **Docs.** API page: registries, `/api/jobs/{id}/events`, fallback rule; frontend page: `watchJob`; `docs/INDEX.md` locator rows | `docs/reference/api.md`, `docs/reference/frontend-modules.md`, `docs/INDEX.md` |

`PhotoSolvePage.vue::pollScreen` polls a resource, not a job; it stays polling.

## Tests

- Step 1: existing `tests/test_server/test_region_tags.py` cases pass with the status shape unchanged (plus `progress`, `alive`); new: a finished task is removed by `JobRegistry.sweep()` once its TTL has passed (the sweep only runs from `start()`, so the test starts a second job after advancing the clock; an idle server keeps a finished task until the next start); cancel stops the loop; `/api/jobs/{id}` finds a ski-detect job.
- Step 2: `wait_change` returns on `update`, on `finish`, on `cancel`, and on timeout with the same version.
- Step 3 (TestClient streaming): a job that updates twice then completes yields 3 `status` events then closes; unknown id 404; an already-finished job yields one event then closes; keepalive appears when idle (timeout patched short).
- Steps 4–6: vitest with a fake `EventSource`: events drive `onStatus`; early `error` calls the fallback poll once; `close()` closes the source.
- Main thread after the batch: full suite and `tests/e2e` (export pipeline, cities fetch).

## Risks

- **Thread pool exhaustion.** Each open stream holds a threadpool worker while waiting. Mitigation: `wait_change` timeout 15 s, so each wait is short and the generator yields between waits; at most a handful of concurrent jobs in a single-user app.
- **Proxies buffer SSE.** Local only today; `X-Accel-Buffering: no` and the polling fallback cover F-CLOUD later.
- **Status shape drift.** If the stream and the status route serialise separately, they diverge. Step 3 reuses one serialiser per kind.

## Acceptance

- `region_tags._TASKS` gone; ski detection visible at `/api/jobs/{id}`, cancellable, removed by the registry's next sweep after its TTL (a sweep runs when a job starts, not on a timer).
- `GET /api/jobs/{id}/events` streams status for every registry kind and closes on a terminal state.
- In the browser, an export and a city fetch show no `/status` polling requests in the Network tab when SSE works, and fall back to polling when the stream is blocked (test by patching `EventSource` away).
- No new Python or npm dependency; full suite, vitest, build, lint, e2e green.
