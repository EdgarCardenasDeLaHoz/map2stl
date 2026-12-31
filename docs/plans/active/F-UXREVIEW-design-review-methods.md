# F-UXREVIEW — Structured design review of the app

_Proposed 2026-12-30 from the architecture review. Status: approved 2026-12-30 (user)._

_Progress 2026-12-31: phase 0 done (batch 1: visual baselines and axe-core); phases 1-2 run in batch 13, phase 3 is the user's._

Applies established review methods the project has not used yet (heuristic evaluation, cognitive
walkthrough, automated accessibility, visual regression, states inventory, usage funnels, usability
testing with SUS) to the browser app, with a dedicated pass on Settings, starting with the Extrude
phase, which the user reports as confusing. Findings go to `docs/issues.md`; fixes follow
`docs/design-guidelines.md` (mockup PNG first, then build, then compare).

## What has been used already

- Design guidelines and mockup-before-build (`docs/design-guidelines.md`, "Tooling").
- Screenshot layout audits: `Code/claude/scripts/ui_screens.py`.
- One-off audits: `docs/history/audits/accessibility-audit.md`, `ui-audit-2026-09-30.md`,
  `AUDIT-2026-10-13-extrude.md`.
- The local usage log ([F-USAGE](F-USAGE-local-usage-log.md)).

None of these runs continuously, and none measures whether a new user can finish a task.

## Phases

### Phase 0 — Guards before the client refactors (runs first)

Must land before the client steps of [F-GLOBALS](../done/F-GLOBALS-client-module-wiring.md) and
[F-SPLITFILES](../done/F-SPLITFILES-giant-modules.md), so those refactors are checked against it.

1. **Visual regression**, in pytest-playwright (Python), not JS `toHaveScreenshot`. For each tab
   (Explore, Edit, Extrude) and each Settings page on the seeded e2e database (map tiles stubbed
   in `tests/e2e/conftest.py`, fixed viewport 1300×820, animations off), take `page.screenshot()`
   and compare it with the committed baseline using Pillow and numpy and a small tolerance
   (mean absolute difference and a changed-pixel fraction, both set in one constant). A
   `--update-baselines` pytest option rewrites the baselines. Baselines are committed under
   `tests/e2e/baselines/`. Files: new `tests/e2e/test_visual.py`, `tests/e2e/conftest.py`
   (the option and the compare helper).
2. **Automated accessibility.** Inject `axe-core` and run it on the same screens: add the npm
   devDependency `axe-core` to `package.json` (no Python dependency), load
   `node_modules/axe-core/axe.min.js` with `page.add_script_tag`, then
   `page.evaluate("axe.run()")`. Fail on "serious" and "critical" violations, with a reviewed
   allowlist for existing ones (each allowlist entry is an issue in `docs/issues.md`).
   Files: new `tests/e2e/test_a11y.py`, `package.json`.

`pytest.ini` excludes `tests/e2e` from default runs (`norecursedirs`), so these tests are not
in the normal suite. The gate is a process rule: the main thread runs
`~/.venvs/map2stl/Scripts/python -m pytest tests/e2e/ --browser chromium` after every client
batch (see [F-ARCH2-execution-order](F-ARCH2-execution-order.md)). Every JS step of F-GLOBALS
and F-SPLITFILES requires the baselines to exist first.

### Phase 1 — Expert reviews (after the architecture batch)

3. **Heuristic evaluation.** Every screen and Settings page against Nielsen's ten heuristics; each
   finding has a screenshot, the heuristic, a severity 0–4 and a proposed fix. Output:
   `docs/history/audits/ux-heuristic-<date>.md`, and severity 3–4 items in `docs/issues.md`.
4. **Cognitive walkthrough** of four core tasks as a first-time user: open a region and see terrain;
   add water and a city; set size and export an STL; build and download a city print. At each step:
   will the user know what to do, see the control, connect it to the goal, and see progress?
5. **States inventory.** For each panel: empty, loading, slow (over 5 s), failed, and offline
   states, with what is shown today. Gaps become issues.
6. **Keyboard-only and 200 % zoom pass** on the same four tasks.

### Phase 2 — Settings review (Extrude first)

7. **Inventory.** Every setting in the Extrude phase, then Edit and the Settings pages: label, where
   it appears, default, unit, what it changes in the output, whether a beginner needs it, and
   duplicates (the same value set in two places). Cross-check with the server-owned defaults from
   [F-DEFAULTS](../done/F-DEFAULTS-server-owned-settings.md).
8. **Usage evidence.** From `output/usage/*.jsonl`: which settings are ever changed, which are
   changed and then reverted, and where sessions stop before export.
9. **Regrouping proposal.** Group by the user's goal (size and fit on the bed, detail, base and
   frame, layers, advanced), apply "beginner first, tools in Settings", and mock it up as PNGs for
   approval before any code. Optional with the user: an open card sort of the setting names, then a
   tree test ("where would you change the base thickness?") on the proposed grouping.
10. **Build and compare** the approved grouping; visual baselines are updated in the same change.

### Phase 3 — Usability test (run by the user)

11. A session script: the four tasks from step 4, think-aloud instructions, what to note.
12. After each session, the 10-question SUS questionnaire; the score is recorded per release so
    redesigns can be compared. Three to five sessions per round.
13. Findings merged into `docs/issues.md`, ranked with the Phase 1 findings.

## Risks

- Screenshot baselines are brittle across fonts and GPUs: run them only in the e2e browser (Edge
  fallback) at one fixed viewport, and use a small pixel tolerance.
- An axe allowlist can become permanent: every entry must have an issue line.
- Settings regrouping changes where controls are; the user guide screenshots
  (`docs/guides/`) need retaking in the same change.

## Acceptance

- Visual and accessibility tests exist in `tests/e2e/`, baselines are committed, and the main thread has run them green before the client refactors start and after each client batch.
- Heuristic, walkthrough and states reports exist, with severity 3–4 items in `docs/issues.md`.
- The Extrude settings regrouping is approved as a mockup and built.
- A session script and SUS form are ready for the user.
