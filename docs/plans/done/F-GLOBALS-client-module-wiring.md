# F-GLOBALS — Wire the browser client with imports, not `window.X =`

_Proposed 2026-12-30 from the architecture review. Status: done 2026-12-31 (batch 10, steps 1-14; batch order in [F-ARCH2](../active/F-ARCH2-execution-order.md)).

Scope: replace the `window.X =` assignments that wire `app/client/static/js/` together with ES
imports or `appState` keys, one module folder per step, and add a lint rule so new ones cannot
appear. Behaviour does not change; globals that tests, debugging or HTML genuinely need stay, in
one allowlisted place.

## Evidence

Counts from `grep -E 'window\.[A-Za-z_$][A-Za-z0-9_$]*\s*=[^=]'` on 2026-12-30, `vendor/` excluded.

- **279 (file, name) writes, 276 distinct names.** By folder: `modules/layers` 84,
  `export` 54, `core` 43, `ui` 28, `dem` 20, `map` 10, `events` 8, `regions` 6, top-level
  `app.js` 24, `guides.js` 1, `reports.js` 1. `appState` and `showToast` are written twice.
- **Vue writes too:** `vue/components/dem/CityBuildingsPanel.vue` assigns 8 functions with
  `(window as any).X =` (`openCityBuildingsPanel`, `toggleCityBuildingsPanel`, …); Vue reads 65
  distinct `(window as any).X` names (top: `appState` 18, `showToast` 12, `api` 10).
  `vue/window.d.ts` types the bridge.
- **The 3x `/api/regions/printed` fetch is a double load, not a bundler quirk.**
  `index.html` loads `/static/js/vue-main.js` and `/static/js/main.js`.
  `app/server/server.py::serve_static` looks in `app/client/static` *before* `dist/`, so
  `main.js` is served as **raw source** (its whole unbundled import graph), while
  `vue-main.js` exists only in `dist/` and is the Vite bundle. Any module imported by both
  graphs runs twice with separate module state. 14 modules are in both:
  `export/cut-state`, `gcode-view`, `pieces-utils`, `print-scale`, `layers/building-heights`,
  `city-detail`, `city-fetch`, `hydrology-print`, `landmark-overrides`, `layer-stack-state`,
  `pano-heights`, `view-rotation`, `regions/printed-models`, `region-geometry`. Eight hold
  module-level mutable state. `modules/regions/printed-models.js::_shared` on
  `window.__printedModelsShared` is the workaround; `dist/js/main.js` is built but never served.
- **Classification** (a name may fall in more than one class):
  - (a) cross-module calls that can become imports: most of the 276. 34 names are never
    referenced outside the writing file (e.g. `renderBorders`, `computeCompositeDem`,
    `undoCurve`) and can simply be dropped.
  - (b) shared state: `appState` (`modules/core/state.js::appState`, a Proxy over
    `set/get/on/off`) already exists. State-like globals outside it: `_cityRenderState`,
    `waterMaskCache`, `newRegion`, `usageLog`, `_demSettings`, `guidesPage`. Constants that
    belong in a module export: `CITY_MAX_DIAG_KM`, `CITY_COARSE_MAX_DIAG_KM`,
    `GEO_M_PER_DEG_LAT/LON`, `DEM_CANVAS_SELECTOR`, `TOAST_MAX_VISIBLE`, `EV`, `events`.
  - (c) legitimately global: Playwright `tests/e2e` reads `appState` (33), `getCoordinatesData`,
    `selectCoordinate`, `_updateCitiesLoadButton`, `loadWaterMask`, `haversineDiagKm`,
    `CITY_MAX_DIAG_KM`, `renderCombinedView`. Vitest `tests/js` stubs or reads ~20 (top:
    `appState` 19, `renderDEMCanvas` 10, `loadWaterMask`, `waterMaskCache`, `toast*`, `loadDEM`,
    `clearAllLayerBuffers`, `_modelViewerAutoRebuild`). `reports.js` is a classic script whose
    `window.reportsPage` the tests use. Error overlay in `templates/index.html` only listens.
  - (d) HTML handlers: one. `modules/dem/dem-main.js` (~line 307) writes
    `onclick="window.loadDEM._controller…"` into `innerHTML`. No `on*=` in templates.
- **Lint:** `eslint.config.js` has no rule on globals; `npm run lint` covers
  `app/client/**/*.{js,ts,vue}`.

## Steps

Each step is one agent, and steps 3–14 run one at a time (a folder step edits importers, Vue
files, tests and the allowlist across folders, so no two are disjoint). Every step ends with
`npx vitest run`, `npm run build`, `npm run lint`. The whole plan runs after all F-SPLITFILES JS
steps (1–8), after F-DEFAULTS step 8, and after the [F-UXREVIEW](../active/F-UXREVIEW-design-review-methods.md)
phase 0 baselines exist; the main thread runs `tests/e2e` after each step
(see [F-ARCH2-execution-order](../active/F-ARCH2-execution-order.md)).

1. **One module graph (decided: one bundle entry).** `index.html` loads only `vue-main.js`
   (the Vite bundle). `vue/main-vue.ts` loads the legacy code with
   `await import('../main.js')` placed **after** `app.mount(...)`: ES `import` statements are
   hoisted, so a static `import '../main.js'` would run the legacy code before the Vue app
   mounts. Remove the `main.js` script tag, delete `_shared` / `__printedModelsShared`, and check
   the Network tab shows one `/api/regions/printed`. The other option (preferring `dist/` in
   `serve_static`) is rejected. Rewrite `tests/test_server/test_static_route.py::test_static_file_still_served`
   as needed (it requests `/static/js/main.js` and expects `main.js` in the first 200 bytes).
   Files: `vite.config.js`, `app/client/templates/index.html`, `vue/main-vue.ts`,
   `modules/regions/printed-models.js`, docs on the dev loop (`docs/` frontend page). Tests:
   `tests/test_server/test_static_route.py`, `tests/e2e/test_smoke.py`.
2. **Lint guard, baseline mode.** `no-restricted-syntax` on
   `AssignmentExpression[left.type='MemberExpression'][left.object.name=/^(window|globalThis)$/]`
   (covers `=` and `||=` / `??=`; the selector must also match bracket writes such as
   `app.js:250 window['getSelectedRegion'] =`, where the property is a literal), plus the
   `TSAsExpression` form and `Object.assign(window, …)`. Scoped to `app/client/**` only:
   `tests/js` stubs write `window` on purpose. Excluding names in
   `eslint/window-globals.allow.js` (generated from today's 276; each later step deletes its
   lines). Files: `eslint.config.js`, `eslint/window-globals.allow.js`,
   `scripts/list-window-globals.mjs` (prints the per-folder table above).
3. **Hooks file.** Create `modules/core/test-hooks.js`: the only module that assigns class (c)
   names, from imports, with a comment per name saying which test uses it. Replace the inline
   `onclick` in `dem-main.js` with `addEventListener`. Files: those two, `main.js`.
4. **Constants and state.** Constants (list above) become exports of
   `modules/core/constants.js`; state-like globals become `appState` keys or module exports.
   Files: `modules/core/*`, writers and readers found by grep, `vue/window.d.ts`.
5. **`modules/core`, except `showToast` and `api`** (43 writes): `escapeHtml`, `events` etc.
   become imports in every caller (legacy and Vue). Vitest stubs move to `vi.mock(<path>)`.
6. **`showToast` and `api`**, on their own: about 195 and 66 references across legacy, Vue and
   tests. Same method; `usage-log.js` wraps `showToast`, so route the wrap through the
   exporting module (see Risks).
7. **`modules/map` + `modules/regions`** (16).
8. **`modules/dem`** (20).
9. **`modules/layers` part 1**: `stacked-layers`, `layer-stack-state`, `city-*`, `composite-*`,
   `mesh-*` (about half of 84; Vue's Layers rail callers in `window.d.ts` move to imports).
10. **`modules/layers` part 2**: water, rivers, trails, borders, final height, view rotation.
11. **`modules/export`** (54). Needs F-SPLITFILES steps 1–4 (model-viewer split) done so the
    bridge block is edited once.
12. **`modules/ui` + `modules/events`** (36).
13. **`app.js`, `guides.js`; `CityBuildingsPanel.vue` bridge** → exported functions in a small
    module or Pinia store; shrink `vue/window.d.ts` to the hook names.
14. **Lock.** Baseline list is now only the hooks file and `reports.js`; rule becomes
    "error, allowlist by file". Update `docs/` frontend architecture page and `docs/INDEX.md`.

Files touched per folder step: the folder's modules, every importer found by
`grep -rn "window\.<name>"` (legacy, Vue, tests), `eslint/window-globals.allow.js`.

## Tests

- Per step: `npx vitest run`, `npm run build`, `npm run lint` (agents run only these).
- Vitest files that stub a moved global switch to `vi.mock` or import the hook; none deleted.
- After each batch, main thread: Playwright `tests/e2e` and a click-through of Explore, Edit,
  Model, Export.

## Risks

- **Load order.** `main.js` imports modules for side effects in a fixed order; a global read at
  import time that becomes an import may now run earlier. Keep side-effect imports in `main.js`.
- **Cycles.** Window calls hide cycles (`export-handlers` ↔ `model-viewer`); real imports are
  fine for call-time use, not for top-level use. Lint `import/no-cycle` is not configured.
- **Dev loop (step 1).** Today editing a module needs no build; serving the bundle means
  `npm run build` or the Vite dev server after every JS edit.
- **Late-bound overrides.** Some modules wrap a global (`usage-log.js` wraps `showToast`);
  an import binds the unwrapped function. Route the wrap through the exporting module.

## Acceptance

- One `/api/regions/printed` request on page load; `__printedModelsShared` gone.
- `window.X =` writes only in `modules/core/test-hooks.js` and `reports.js`; lint fails on any
  other.
- Vitest, build, lint, Playwright green; no UI behaviour change in the click-through.
