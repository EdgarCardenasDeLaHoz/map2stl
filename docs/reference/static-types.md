# Static types (pyright)

Pyright in basic mode checks `geo2stl`, `city2stl` and `app` against per-package baselines of known errors; only new errors fail. Read this to run the check, update a baseline, or know when it may grow.

## Run

```
~/.venvs/map2stl/Scripts/python scripts/pyright_baseline.py <geo2stl|city2stl|app_core|app>
```

- Needs `npm install` once per PC (pyright is a pinned devDependency; `npx pyright`).
- The script passes `--pythonpath ~/.venvs/map2stl/Scripts/python.exe`; config is `pyrightconfig.json` (basic, Python 3.11, `skyline`, `photo_label`, tests excluded).
- A run takes about a minute. `app_core` (`app/server/core/`) and `app` (the rest) are two baselines from one run on `app`: pyright run on the subfolder alone mis-resolves imports.
- `.githooks/pre-push` runs every `typecheck/baseline/*.json` in its background block.

## Baselines

- `typecheck/baseline/<name>.json`: one row per (repo-relative file, rule, message) with a count; no line numbers, no absolute paths.
- New keys (or a higher count) fail and are printed. Vanished keys print "baseline can shrink".
- `--update` rewrites the file and refuses growth. `--update --allow-grow` is a human decision, e.g. after moving a file (the file part of every key changes; review the diff as a rename).
- Fix errors with annotations (`Self`, `X | None`); a fix that needs a behaviour change goes to `docs/issues.md`.

Plan: [F-PYRIGHT](../plans/done/F-PYRIGHT-static-types.md).
