# F-PYRIGHT — Static type checking with a baseline

_Proposed 2026-12-30 from the design comparison. Status: done 2026-12-31 (steps 0-6)._

Scope: the repo has no type checker (no `pyrightconfig.json`, no `[tool.pyright]`/`[tool.mypy]`, no `mypy.ini`), yet more than half of its functions carry return hints that nothing verifies. This plan adds pyright in basic mode, package by package, with a per-package baseline of today's errors so only new errors fail, wires it into the pre-push hook, and tightens it gradually.

## Evidence

Counted 2026-12-30 on the working tree (single-line `def` grep, so multi-line signatures undercount hints; excludes `skyline/`, `photo_label/`, tests).

| Package | Files | Lines | `def`s | with `->` |
|---|---|---|---|---|
| `geo2stl` | 28 | 11.2k | 439 | 218 |
| `city2stl` | 72 | 25.1k | 920 | 534 |
| `app` | 89 | 21.9k | 851 | 523 |
| `tools` | 50 | 16.9k | 391 | 179 |

- **Error counts: measured in step 1, see below.**
- Lint today: `ruff.toml` (E, W, F, I, B, UP), run on staged files by `.githooks/pre-commit`. `.githooks/pre-push` runs pytest on a clean worktree checkout and, in the background, `npx vitest run` and `npx eslint app/client/static/js`; ruff is not in pre-push.
- `package.json` devDependencies already carry `typescript`, `vitest`, `eslint`; `node_modules/` is installed and junctioned into the pre-push checkout.
- `numpy2stl` is a sibling repo (`../numpy2stl`) with its own history: out of scope here; it can copy this setup later in its own plan.
- `skyline` and `photo_label` become top-level packages ([F-SKYLINEPKG](../active/F-SKYLINEPKG-skyline-own-package.md), [F-PHOTOLABEL](F-PHOTOLABEL-out-of-city2stl.md)); research code, excluded until a later pass.

### Measured pyright errors (step 1, 2026-12-31, pyright 1.1.414, basic, venv `~/.venvs/map2stl`)

| Package | Errors | Top rules |
|---|---|---|
| `geo2stl` | 73 (68 after step 2) | ArgumentType 43, AttributeAccessIssue 10, GeneralTypeIssues 9 |
| `city2stl` | 322 | ArgumentType 118, OptionalSubscript 54, CallIssue 38, AttributeAccessIssue 31 |
| `app` (whole) | 635 | ArgumentType 252, AttributeAccessIssue 252, ReturnType 47 |
| `tools` | 186 | ArgumentType 51, AttributeAccessIssue 42, OptionalMemberAccess 23 |
| `app/server/core` alone | 709 | UndefinedVariable 539 (more than all of `app`: re-measure in step 5 before trusting) |

## Decision

- **Tool: npm devDependency `pyright`** (approved 2026-12-30, user), pinned exactly in `package.json` (and `package-lock.json`). **Installed in the worktree on branch `arch-improvements`** by the main thread at batch time, so both files change on the branch; the OneDrive checkout gets them by pull plus `npm install` (user step on each PC). Reason: the node toolchain is already installed on both PCs and junctioned into the pre-push checkout; no change to the shared venv (never `pip install` from a worktree), and the version is locked with the other dev tools. Run as `npx pyright --pythonpath ~/.venvs/map2stl/Scripts/python.exe` so imports resolve against the shared venv without a path in the config.
- **Mode: `basic`**, `pythonVersion` 3.11 (ruff's target), `reportMissingTypeStubs` off, `reportMissingImports` on.
- **Baseline: plain pyright has no baseline feature**, so `scripts/pyright_baseline.py` runs `pyright --outputjson` for one package, keys each diagnostic by (repo-relative file path with forward slashes, rule, message) with line numbers dropped (never an absolute path: the worktree, the pre-push checkout and the OneDrive checkout all differ), and compares against `typecheck/baseline/<package>.json`. New keys fail; vanished keys print a "baseline can shrink" hint, and `--update` rewrites the file (shrink only unless `--allow-grow`, which a human passes).
- **Order:** `geo2stl` (smallest, a library, lowest layer), then `city2stl`, then `app/server/core`, then the rest of `app` (`routers`, `session`); `tools` last or never.

## Steps

One agent per step, in order. Python tests as `~/.venvs/map2stl/Scripts/python -m pytest <files>` from the worktree root.

| # | Step | Files touched |
|---|---|---|
| 0 | **Install (user-approved, main thread).** `npm install --save-dev --save-exact pyright` in the worktree on `arch-improvements`, commit `package.json` + `package-lock.json` on the branch. No agent runs installs. Each PC then pulls and runs `npm install` in the OneDrive checkout (user step) | `package.json`, `package-lock.json` |
| 1 | **Config and measure.** `pyrightconfig.json` (basic, `include` empty: packages are passed per run, `exclude` skyline/photo_label/tests/notebooks/node_modules). `scripts/pyright_baseline.py` (run, key, compare, `--update`). Run it on each of the four packages and record error counts per package and per rule in this plan's Evidence table (counts only, no fixes) | `pyrightconfig.json`, `scripts/pyright_baseline.py`, `tests/test_tools/test_pyright_baseline.py` (new; `test_tools/` is the [F-TESTLAYOUT](F-TESTLAYOUT-tests-mirror-packages.md) folder for repo tooling, there is no `tests/test_scripts/`; keying drops line numbers and keeps repo-relative paths; new key fails; shrink passes) |
| 2 | **geo2stl.** Write `typecheck/baseline/geo2stl.json`; fix the cheap classes in one pass if they are under ~30 (wrong `Optional` returns, missing `-> None`); never change behaviour; shrink the baseline | `typecheck/baseline/geo2stl.json`, `geo2stl/*.py` (annotations only) |
| 3 | **Pre-push.** In `.githooks/pre-push`, beside vitest and eslint in the background block: `"$PYTHON" scripts/pyright_baseline.py geo2stl` (and every package with a baseline file); failure blocks the push with the new diagnostics printed. Runs on the clean checkout, `node_modules` already junctioned | `.githooks/pre-push`, `scripts/README.md` |
| 4 | **city2stl.** Baseline file, cheap fixes, add to pre-push list (the hook globs `typecheck/baseline/*.json`, so adding a file is enough) | `typecheck/baseline/city2stl.json`, `city2stl/**` (annotations only) |
| 5 | **app/server/core**, then **app** remainder as a second baseline. FastAPI handlers returning `JSONResponse` vs dict are the expected bulk; prefer `-> JSONResponse` annotations over casts | `typecheck/baseline/app_core.json`, `typecheck/baseline/app.json`, annotations |
| 6 | **Tighten.** Per package whose baseline reached zero: `strict` for that package via a `pyrightconfig.json` `executionEnvironments`/`strict` entry, new baseline. Docs: tooling reference page (how to run, how to update a baseline, when growth is allowed), `docs/INDEX.md` row, `docs/decisions/repo-tooling-docs.md` | `pyrightconfig.json`, `typecheck/baseline/*.json`, docs |

## Tests

- `tests/test_tools/test_pyright_baseline.py` (step 1): a fake `--outputjson` payload; the same diagnostic on another line is not new; a new message fails with exit 1; a vanished one exits 0 with the shrink hint; `--update` refuses growth without `--allow-grow`.
- Steps 2, 4, 5: `$PYTHON scripts/pyright_baseline.py <pkg>` (the venv interpreter, `~/.venvs/map2stl/Scripts/python`, never bare `python`) exits 0; the full suite (main thread) is unchanged, because only annotations change.
- Step 3: a scratch commit adding `def f() -> int: return "x"` in `geo2stl/` fails pre-push (checked by hand, not committed).

## Risks

- **Pre-push time.** Pyright on ~60k lines takes tens of seconds; it runs in the background block with vitest/eslint, so it overlaps pytest (minutes). Measure in step 3; if it extends the push, check only packages with files changed in the pushed commits.
- **Baseline keys churn on refactors.** Moving a file (F-CORESPLIT, F-SPLITFILES) changes the file part of every key. Mitigation: this plan runs after the file moves; later moves rewrite the baseline in the same commit (`--update --allow-grow`, reviewed in the diff as a rename).
- **Untyped third-party packages** (numpy2stl, rasterio, trimesh) produce `Unknown` noise in basic mode; `reportMissingTypeStubs` off and no `strict` until step 6 keep this quiet.
- **Annotation-only fixes that are not.** Adding `-> None` to a function that returns a value elsewhere reveals real bugs; such finds go to `docs/issues.md`, not silently into the fix step.

## Acceptance

- `npx pyright` runs from the repo root with the shared venv; `scripts/pyright_baseline.py` exits 0 for `geo2stl`, `city2stl`, `app_core`, `app`.
- Pre-push fails on a new type error in any baselined package and passes otherwise.
- Baseline counts recorded per package, and each step's count is no higher than the previous step's.

## Decisions

[docs/decisions/repo-tooling-docs.md](../../decisions/repo-tooling-docs.md), entry "Pyright with per-package baselines". How to run it: [reference/static-types.md](../../reference/static-types.md).

## Outcome

Baselines: `geo2stl` 68, `city2stl` 322, `app_core` 145, `app` 454 (was 490 before step 5's `Self` fixes). No package reached zero, so step 6 made nothing `strict`; `tools` has no baseline (186 errors measured, "last or never").
