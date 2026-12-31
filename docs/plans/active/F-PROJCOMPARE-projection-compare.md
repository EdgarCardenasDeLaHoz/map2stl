# F-PROJCOMPARE — compare every projection side by side in Edit

Approved 2026-12-31 (user, with mockup). A "Compare projections" button in Edit opens a
full-screen view that shows the DEM loaded in Edit rendered by the server in every projection,
with distortion numbers, at one print scale; clicking a panel applies that projection.

Mockups: [projection-compare.png](../../mockups/projection-compare.png) (top, mercator hovered),
[projection-compare-scrolled.png](../../mockups/projection-compare-scrolled.png) (end, laea current).
Mockup script: real reprojections through `geo2stl/projections.py::project_coordinates`.

## Decisions (user, 2026-12-31)

- **Render on the server, one PNG per projection.** The server already owns the projection code
  that builds the print (`geo2stl/proj`), so each panel is the print's real geometry. A browser
  re-implementation would be a second copy that drifts. Warping a 600 px grid costs about 0.05 s,
  so there is no job: the client sends 11 parallel GETs and each panel fills in as it arrives.
- **Shaded relief** (hillshade, azimuth 315°, altitude 45°, same colouring as the mockup).
- **All projections** in a 3-column grid of ~400 px panels that scrolls (600 px panels do not fit
  three across at 1300 px).
- **Order:** the current projection first, then the rest by ascending max scale error.
- **Same print scale** across panels: the current projection's printed width sets mm per pixel.
- **Per panel:** name, one-line description, max scale error %, area error %, printed width ×
  height mm; "Current" badge; hover shows "Use this projection", which saves the region's
  `projection.projection` through the normal settings GET/merge/PUT and closes the view.
- **Header toggle** draws the latitude/longitude grid on every panel (client side, through
  `modules/dem/graticule.js`, which already mirrors the projection rules).
- **Source DEM:** the one Edit has loaded (same source, dim and water subtraction), not a new fetch.
- **`equal_area` gets a real implementation** (cylindrical equal-area). Today it is accepted by
  `app/session/_terrain_session/_constants.py::_VALID_PROJECTIONS` but has no branch in
  `project_coordinates`, so it silently renders as another projection.

## API contract (both streams build to this)

`GET /api/terrain/projection-preview?region=<name>&projection=<id>&width=400`
- 200 `image/png` (hillshaded relief, longest side = `width` px, transparent outside the
  projected footprint).
- Headers: `X-Scale-Error-Max` (fraction), `X-Area-Error-Max` (fraction), `X-Print-Width-Mm`,
  `X-Print-Height-Mm`, `X-Aspect` (projected width / height). `Cache-Control: private, max-age=300`
  and an `ETag` from (DEM cache key, projection, width).
- Print size: the region's export width (mm) applies to the *current* projection; others scale by
  their projected extent relative to it, so sizes are comparable.
- 404 unknown region; 409 when the region has no DEM cached yet (the client shows "Load the DEM in
  Edit first"); 422 unknown projection. Errors use the shared error shape.
- `GET /api/settings/projections` gains `description` (one line) per projection.

## Steps

| # | Step | Files | Owner |
|---|---|---|---|
| 1 | `equal_area` in `project_coordinates` (+ `graticule.js` rule, + `proj/info.py`), tests both sides | `geo2stl/projections.py`, `geo2stl/proj/`, `modules/dem/graticule.js` | backend |
| 2 | Distortion metrics: numerical Jacobian of each forward formula over the bbox → max scale error, max area error, projected aspect (`geo2stl/proj/distortion.py`), tests against known values (mercator area at 60° = 4×) | `geo2stl/proj/` | backend |
| 3 | Preview renderer: Edit's cached DEM → reproject → hillshade → PNG; LRU cache | `app/server/core/dem/projection_preview.py` | backend |
| 4 | Route + response model + OpenAPI fixture + `gen:api`; descriptions in the projections list | `app/server/routers/_terrain/`, `app/api_models/` | backend |
| 5 | Vue overlay `ProjectionCompare.vue`: grid, ordering, lazy parallel loads, panel states (loading, error), Current badge, hover apply, graticule toggle, Esc/× close, keyboard focus | `app/client/static/js/vue/` | frontend |
| 6 | "Compare projections" button next to the projection setting in Edit | Edit settings panel | frontend |
| 7 | Tests: vitest (ordering, apply merges settings, header parsing), e2e (open, 11 panels load, apply changes the setting), a11y screen entry; compare the build to the mockup | `tests/js/`, `tests/e2e/` | frontend |
| 8 | Docs: `docs/reference/api.md` row, user guide line, INDEX | docs | frontend |

## Acceptance

- Every projection id the server accepts renders a distinct, correct panel; `equal_area` is real.
- Opening the view on a region with its DEM cached shows all panels within ~2 s locally.
- Clicking a panel changes the region's projection and the Edit preview follows.
- The build screenshot matches the mockup's layout.

## Progress

- 2026-12-31: plan and mockup approved.
- 2026-12-31: steps 5-8 built (frontend): `vue/components/dem/ProjectionCompare.vue`, `vue/lib/projection/compare.ts`, the Compare projections row in Edit's Canvas group (`layerGroups.ts` -> hidden `#projectionCompareBtn` in `ProjectionSection.vue`), `equal_area` option in the projection select, vitest `tests/js/projectionCompare.test.js`, e2e `test_compare_projections_opens_loads_every_panel_and_applies` (skips until the route exists), docs. Open: a11y/visual screen entry (needs baselines from a run with the route), unskip e2e after the backend merge.
