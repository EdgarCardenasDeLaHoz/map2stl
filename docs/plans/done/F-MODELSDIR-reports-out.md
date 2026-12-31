# F-MODELSDIR — Keep models/ for model files only

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 0; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: move the two Phase G PDF reports out of `models/` into `docs/history/ml-height/phase-g/`
beside the Phase G write-ups, and fix the links. `models/` then holds only what code loads or
writes: `roof_shape_gbm.joblib`, `scoreboard.json` and its `README.md`.

## Evidence

- `git ls-files models` (2026-12-30): `PHASE_G_FINAL_REPORT.pdf` (56 KB),
  `PHASE_G_STATUS_REPORT.pdf` (68 KB), `README.md`, `roof_shape_gbm.joblib`,
  `scoreboard.json`. No Python file reads or writes the PDFs; their generator
  (`scripts/phase_g.py report`) no longer exists.
- `docs/history/ml-height/phase-g/` holds the Phase G notes (`PHASE-G-FINAL-SUMMARY.md`,
  `PHASE-G-STATUS-FINAL.md`, ...): the natural home.
- Mentions of `PHASE_G_`: `models/README.md:9`,
  `docs/history/ml-height/phase-history/PHASE-G-README.md:189,201`,
  `docs/history/ml-height/phase-history/QUICK-START.md:22,61`.
- `.gitattributes` marks `*.pdf binary`; `.gitignore` ignores `models/*_inspect.pdf` only.

## Steps

1. **Move and relink, one commit.** `git mv models/PHASE_G_*.pdf
   docs/history/ml-height/phase-g/`; in `models/README.md` drop the PDFs from line 9 and link
   the new folder; in `PHASE-G-README.md` and `QUICK-START.md` point the "Output" lines at
   the new path (history files: link fixes only, per `docs/history/README.md`); add the two
   PDFs to `docs/history/ml-height/README.md` if it lists the phase-g folder's files.
   Files: the two PDFs, `models/README.md`, `docs/history/ml-height/phase-history/
   {PHASE-G-README,QUICK-START}.md`, `docs/history/ml-height/README.md`.

## Tests

- `grep -rn "models/PHASE_G_"` returns nothing; the doc link check passes.
- No code change; `tests/test_roof*` unaffected (sanity run only). Run it as `~/.venvs/map2stl/Scripts/python -m pytest tests/test_roof* ...` from the worktree root, never bare `pytest`. Batch order: [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md).

## Risks

- None beyond a stale link in a history page; mkdocs builds `docs/` only, so the PDFs are
  now in the doc tree (124 KB), which is fine.

## Acceptance

- `models/` contains only `README.md`, `roof_shape_gbm.joblib`, `scoreboard.json` (plus
  ignored `*.pt`); both PDFs open from `docs/history/ml-height/phase-g/`.
