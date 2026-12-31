# F-LOGGING — Library and app code log, CLI code prints

_Proposed 2026-12-30 from the design comparison. Status: approved 2026-12-30 (user)._

Scope: 54 `print(` calls sit in `geo2stl`, `city2stl` and `app` (outside `skyline`, `photo_label` and tests); some are CLI output that belongs on stdout, others are library or server diagnostics that bypass logging and land in the server's console with no level or logger name. This plan classifies each one, turns the library/app ones into `logger` calls, and adds ruff rule T201 so new prints in library and app code fail lint, with per-file ignores for CLI entry points.

## Evidence

Counted 2026-12-30 with `grep -rn "\bprint(" --include=*.py geo2stl city2stl app`, excluding `skyline/` and `photo_label/` (moving to their own packages under [F-SKYLINEPKG](F-SKYLINEPKG-skyline-own-package.md) / [F-PHOTOLABEL](../done/F-PHOTOLABEL-out-of-city2stl.md), out of scope) and tests. `geo2stl` has none. Paths are pre-[F-CORESPLIT](../done/F-CORESPLIT-core-subpackages.md): `app/server/core/city/height/train.py` becomes `app/server/core/city/height/train.py`. **Symbol names are post-[F-IMPORTS](../done/F-IMPORTS-import-structure.md) 2a**, which renames private helpers that `align_edit`, `consensus` and `osm_water` export (`osm_water._layer` is `layer`); this plan runs after it, so resolve by the new names or by the file. Line numbers drift; resolve by symbol.

**Stay (CLI output to stdout, 44 calls)**

| File | Count | Why |
|---|---|---|
| `city2stl/registration/scripts/run_registration.py` | 21 | script, report to stdout |
| `city2stl/registration/scripts/benchmark_micropolitan.py` | 10 | script, result table |
| `city2stl/registration/scripts/robustness_test.py` | 7 | script, result table |
| `city2stl/registration/street_place.py::main` | 3 | `python -m` entry point (argparse), result table |
| `app/server/core/city/height/train.py` `__main__` block | 3 | CLI block in a library module; step 2 moves it into `main()`, per-file ignore |

**Become logging (library / server, 5 calls; plus `_regions.py` below)**

| path::symbol | Count | Becomes |
|---|---|---|
| `city2stl/registration/street_place.py::_terrain_tile` | 1 | `logger.warning` (COP30 unavailable, falling back to SRTM) |
| `city2stl/registration/align_edit.py::api_refetch` | 2 | `logger.warning` (water mask / satellite refetch failed) |
| `city2stl/registration/consensus.py::record_verdict` | 1 | `logger.warning` (cannot read `align_data.js`) |
| `city2stl/registration/osm_water.py::fetch_layer` (renamed from `_layer` by [F-IMPORTS](../done/F-IMPORTS-import-structure.md) 2a, which runs first) | 1 | `logger.info` when `verbose` (keep the flag; it now gates the level, `debug` otherwise) |

**SDK display methods (notebook output by design, 6 calls)**

| path::symbol | Count | Decision |
|---|---|---|
| `app/session/viz.py::plot_data` | 1 | stays: a notebook helper whose output is the point; `# noqa: T201` |
| `app/session/_terrain_session/_export.py::verify` | 1 | stays: the printed table is the method's display; `noqa` |
| `app/session/_terrain_session/_regions.py::regions` | 1 | becomes `logger.info` (a count message, not the display; the DataFrame is returned) |
| `app/session/_terrain_session/_validation.py::settings_table` | 2 | stays: the method exists to print the table; `noqa` |

Totals: 44 stay as CLI, 4 SDK display `noqa`, 6 become logging (five in `city2stl/registration`, one in `_regions.py`). `ruff.toml` selects `E, W, F, I, B, UP` only; no `T20`. The pre-commit hook (`.githooks/pre-commit`) lints staged files with `~/.venvs/map2stl/Scripts/ruff.exe`.

## Steps

One agent per step, in order. Tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root; ruff as `~/.venvs/map2stl/Scripts/ruff check <paths>`.

| # | Step | Files touched |
|---|---|---|
| 1 | **Convert library prints.** Add `logger = logging.getLogger(__name__)` where missing; replace the six calls above with the levels listed (lazy `%s` formatting, `exc_info` not needed: messages already carry the exception). `osm_water.layer` keeps `verbose` semantics. `_regions.py` uses its existing `app.session.terrain_session` logger | `city2stl/registration/street_place.py`, `align_edit.py`, `consensus.py`, `osm_water.py`, `app/session/_terrain_session/_regions.py`, tests that captured stdout for these (`capsys` → `caplog`; grep `capsys` in the registration and session tests first) |
| 2 | **CLI blocks into `main()`.** `height/train.py`: the `__main__` block becomes `main(argv=None)`; `street_place.py::main` already is one. No output change | `app/server/core/city/height/train.py` |
| 3 | **Lint rule.** `ruff.toml`: add `"T20"` to `select`; add `T201` to the **existing** `[lint.per-file-ignores]` keys rather than creating duplicates (TOML rejects a repeated key): `"tools/**"` and `"city2stl/registration/scripts/*"` already exist, so append `"T201"` to their lists; `"city2stl/registration/{street_place,osm_model}.py"` exists too (its `main` prints), append there; `"tests/*"` exists, append; new keys only for `app/server/core/city/height/train.py` and `scripts/**` (`notebooks` is already excluded), and the skyline / photo-label package paths as they stand after F-SKYLINEPKG / F-PHOTOLABEL (they keep their prints until their own pass). The four SDK display calls get inline `# noqa: T201` with the reason. `ruff check .` is clean | `ruff.toml`, `app/session/viz.py`, `app/session/_terrain_session/_export.py`, `app/session/_terrain_session/_validation.py` |
| 4 | **Docs.** One paragraph in the repo-tooling reference: library and app code log through `logging.getLogger(__name__)`; prints only in CLI `main()`s, scripts and SDK display methods; `docs/decisions/repo-tooling-docs.md` entry | `docs/reference/` tooling page, `docs/decisions/repo-tooling-docs.md` |

## Tests

- Step 1: for each converted call, a test that triggers the failure path asserts the message in `caplog` at the stated level and nothing on stdout (`capsys`); existing registration and session tests green.
- Step 2: `python -m app.server.core.city.height.train --help` exits 0.
- Step 3: `ruff check .` clean; a scratch file under `geo2stl/` with a `print(` fails T201 (checked by hand, not committed).
- Main thread after the batch: full suite.

## Risks

- **Server console goes quieter.** Prints showed unconditionally; `logger.info` shows only if the server's log level allows it. Warnings stay visible at the default level; `osm_water`'s progress lines become `info`, matching the rest of the server's progress output.
- **Tests that read stdout.** Any test asserting on `capsys` output of a converted call breaks; step 1 greps for them first.
- **Path churn.** The per-file ignores name paths that F-CORESPLIT, F-SKYLINEPKG and F-PHOTOLABEL move; this plan runs after those moves so it cites final paths.

## Acceptance

- `grep -rn "\bprint(" --include=*.py geo2stl city2stl app` outside the ignored paths shows only the four `# noqa: T201` SDK display lines.
- `ruff check .` clean with `T20` selected.
- Full suite green.
