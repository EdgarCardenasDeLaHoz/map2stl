# F-CUT — Named cuts of a region, saved with every export

_Approved 2026-12-11 (user: "allow me to cut out a region from this region in the extrusion tab,
these cuts will be saved with the exports so regions can be recreated, regions with no cut ...
should assume the cut is the entire region"). Status: planned; mockup round first._

**Done (server half, 2026-12-11):** `core/export/cut.py` (parse, crop, `cut_size`), `ExportContext` hook, city task, `core/export/recipe.py` (build / load / embed in 3MF / zip json / `X-Recipe` header), `POST /api/recipes/import`, default `cuts` setting, tests `tests/test_geo2stl/test_cut.py` + `tests/test_server/test_recipe.py`, docs. **Done (client half, 2026-12-11):** `CutCard.vue` + `cut-map.js` + `cut-state.js` (Cut card under Printed size, viewer chip, size note), every builder sends `cut`/`region_name` (`withCut`; `region_settings` on exports and pre-flight only, not on the preview, so view-only edits do not rebuild), `.json` sidecar from `X-Recipe`, `RecipeImport.vue` + `recipe-import.js`, `cuts` in `collectAllSettings`; tests `tests/js/cutState.test.js`. Not click-tested in a browser. Open: 3MFs inside puzzle zips carry no recipe.

## Goal

In the Extrude tab the user draws a rectangle inside the current region and exports only that
part. A region can keep several named cuts (Granada → "Alhambra", "Albaicín"); "Whole region" is
always first and is what every region and export without a cut means. Every export carries a recipe
(region, cut, settings) so the model can be recreated, and the app can load that recipe back.

## Decisions taken with the user (2026-12-11)

| Question | Answer |
|---|---|
| Shape | Rectangle now; polygons later, so the stored shape is typed (`{"type": "rect", ...}`) |
| Count | Several named cuts per region; "Whole region" is the implicit default |
| Scale | Keep the region's scale: a cut is exactly that piece of the whole-region print (same mm per metre), not refitted to Max size |
| Where drawn | A "Cut" card in the Extrude side panel with a small map; the 3D model shows the cut |
| Saved with exports | Sidecar `.json` next to every download, and the same JSON inside 3MF files |
| Recreate | An Import button that loads a recipe and opens that region, cut and settings |

## What exists today (survey 2026-12-11)

- No user sub-area feature. F-FRAME (`geo2stl/frame.py`, `app/server/core/export/frame_params.py`) is
  server-only and about projection wings; its Custom frame may extend outside the bbox. A cut
  stays inside the region and needs no new fetch.
- Crop precedent: `app/server/core/export/export_params.py::_crop_wings` crops the DEM grid and updates
  `bbox`, so GeoGrid and vector layers stay aligned.
- Pieces (`app/server/core/export/puzzle.py`) split the whole model into bed pieces. A cut is applied
  before the split.
- Region settings blob: `region_settings.settings_json` (`app/server/core/storage/db.py`), written
  wholesale by `modules/ui/presets.js::collectAllSettings`. Defaults in
  `app/server/routers/settings.py::_default_region_settings`.
- Exports: `app/server/routers/export.py` (sync stl/obj/3mf and async `/api/export/start`);
  city exports through `app/server/core/export/city_model_task.py::run_city_model` (zip with stl, 3mf,
  report.json). No export records region or settings; there is no import path.
- Leaflet rectangle code to reuse: `modules/map/bbox-panel.js::initBboxMiniMap`,
  `modules/map/new-region.js`, `region-geometry.js::formatBboxDims`.

## Approach

1. **Data.** Settings group `cuts`: `{"active": "<id>|null", "items": [{"id", "name",
   "shape": {"type": "rect", "north", "south", "east", "west"}}]}`. Always written by
   `collectAllSettings`; missing or `active: null` means the whole region.
2. **Server crop at region scale.** The export request gains `cut` (the active item or null).
   `ExportContext.from_request` crops the region's grid to the cut bbox the way `_crop_wings`
   does and scales the model size by the cut's share of the region's long side (measured in the
   projected grid), so mm per metre equals the whole-region print. City builds get the cut bbox and
   the same scale. One helper, `app/server/core/export/cut.py`, owns validation (inside the region, at
   least a few cells) and the scale arithmetic, so terrain and city use one rule.
3. **Recipe.** `app/server/core/export/recipe.py::build_recipe(region, bbox, cut, settings, export)` →
   `{schema: 1, app_version, created, region: {name, bbox}, cut, settings, export: {format,
   size_mm, mm_per_m}}`. Every async export writes `<name>.json` into its zip/download; the
   city zip already bundles files. Sync terrain downloads become a zip (`.3mf` + `.json`) only if
   the user turns that on; otherwise the client saves the `.json` beside the file (two downloads).
   3MF files embed the recipe as `Metadata/map2stl_recipe.json`.
4. **Import.** `POST /api/recipes/import` takes a `.json` or `.3mf`, returns the recipe after
   checking the schema. The client creates the region if it does not exist (asks first if a region
   of that name exists with a different bbox), applies `settings` and the cut, and opens Extrude.
5. **UI.** A "Cut" card under Printed size (mockup
   `Code/claude/mockups/2026-12-11-region-cut/`): picker (Whole region / named cuts / + New cut),
   a mini map with the region outline and the cut rectangle with corner handles, size and printed
   size readout, Rename and Delete. The Download card gets "Recreate from export…".
6. **Filenames.** `<Region>_<Cut>.<ext>` when a cut is active, so the Printed flag can match cut
   prints later.

## Target files

`app/server/core/export/cut.py` (new), `app/server/core/export/recipe.py` (new), `app/server/core/export/export_params.py`,
`app/server/core/export/export.py`, `app/server/core/export/export_tasks.py`, `app/server/core/export/city_model_task.py`,
`app/server/routers/export.py` (import route), `app/server/routers/settings.py` (default `cuts`),
`modules/ui/presets.js`, `modules/export/export-handlers.js`, a new `vue/components/views/CutCard.vue`
plus `modules/export/cut-map.js`, `ModelContainer.vue`, tests in `tests/` and `tests/js/`.

## Success criteria

- Granada with no cut exports byte-for-byte the same mesh as before (whole region).
- Granada cut "Alhambra" exports a model whose mm per metre equals the whole-region print to
  within 0.5 %, and whose size matches the cut box.
- Every export contains a recipe; importing it on a fresh database recreates the region, the cut
  and the settings, and a re-export has the same face count.
- Cuts survive reload (saved in region settings) and are listed per region.

## Risks

- Projected regions: a lat/lon rectangle is not a grid rectangle under conic projections; crop on
  the projected grid using the cut corners' projected bounds, and document it.
- Recipes outliving schema changes: `schema` number and a tolerant loader that ignores unknown keys.
- The settings blob is replaced wholesale; `collectAllSettings` must always write `cuts`.
