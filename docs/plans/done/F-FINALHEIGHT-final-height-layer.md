# F-FINALHEIGHT — "Final height" layer in the Edit tab

User request 2026-12-01: "can you see in the edit tab what the heightmap of the composite layer is".
Answer was no: `#layerCompositeDemCanvas` exists but only draws the browser-side composite, which
the mesh export no longer uses. The user chose a new layer row (option "New 'Final height' layer").

## Goal

A layer in the Edit rail that draws the height grid the printed terrain is built from, so the
user can see the effect of water subtraction, river carving, the sea cap and tree canopy before
going to Extrude.

## Approach

- **Server route** `POST /api/export/terrain-height` (router `app/server/routers/export.py`, work
  in a new `app/server/core/terrain_height.py`). Body: the same body the city export sends
  (`window.cityExportBody()`). Runs `export_params.py::ExportContext.from_request` and
  `export.py::terrain_stage` (the carve applied into the grid, not the vector-river split) and
  returns `{values_b64 (float32 z in mm), rows, cols, min_mm, max_mm, notes}`. Runs in an executor.
- **Trees:** when `layers.trees.enabled`, add the canopy height (mm) from
  `city2stl/canopy.py::canopy_layer`, resampled onto the terrain grid. Its failure (no lidar)
  leaves the terrain-only grid and adds a note; it never fails the request.
- Buildings, roads and other vector solids are not rasterised: the layer shows terrain, water,
  rivers and canopy. The row's subtitle says so.
- **Client:** a new `EDIT_LAYERS` entry `finalHeight` (stack key `FinalHeight`), canvas and source
  registered in `stacked-layers.js` (`LAYER_CANVAS_IDS`, `LAYER_SOURCES`), source canvas key in
  `stores/app.ts` and `main-vue.ts::ALL_KEYS`. Fetched when switched on and when the export body
  changes (debounced 1.5 s), drawn with `ui-helpers.js::buildColorLUT` (gray by default, a
  colormap row in `layerGroups.ts`). Off by default, not autoloaded.

## Target files

`app/server/core/terrain_height.py` (new), `app/server/routers/export.py`,
`app/client/static/js/vue/stores/editLayers.ts`, `components/dem/settings/layerGroups.ts`,
`modules/layers/stacked-layers.js`, `modules/layers/layer-stack-state.js`,
`modules/layers/final-height.js` (new), `vue/stores/app.ts`, `vue/main-vue.ts`, tests.

## Success criteria

- On Breckenridge the layer shows the rivers cut in and the canopy raised; min/max in the row
  subtitle match the printed model's terrain height range within 1 mm.
- Route test on a synthetic DEM: carve lowers river cells; trees off gives no canopy.
- Switching the layer off cancels nothing else; other layers unchanged.

## Risks

- `terrain_stage` on a large box takes seconds: debounce, show "computing…" on the row.
- Canopy needs network lidar (3DEP): slow on first call; cached afterwards by `canopy.py`.

## Outcome (2026-12-01, done)

Built as planned. Checked on Breckenridge in the browser: 600 × 550 cells, 10.0–87.6 mm; with
Trees on the canopy raises 14 % of cells by up to 1.5 mm (11 s first call). Fixes found while
checking: `cityExportBody()` threw before any preview was built (now reads the live form), the
layer was hidden under Land cover (now raised to the top when switched on), and the switch label
said "in the model". Decisions: [decisions/frontend.md](../../decisions/frontend.md).
