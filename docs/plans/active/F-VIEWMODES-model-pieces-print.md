# F-VIEWMODES — Extrude view modes: Model, Pieces, Print

Status: active (2026-12-05). Mockup approved 2026-12-05. Phases A (Model), B (Pieces) and C (Print) done; leftovers below. User request 2026-12-05: "change the way
the extrude view model is rendered … a color map showing height … trigger the split and see the
individual objects … see how the model would be printed, a gcode viewer … open a view in cura".

## User choices (form, 2026-12-05)

- Height map: render-style toolbar on the 3D view plus a colour bar in mm.
- Pieces: the real split (the same pieces as the download), each piece toggled on/off.
- Print: both an "Open in Cura" button and an in-app G-code viewer.
- Layout: a Model | Pieces | Print switch at the top of the Extrude viewport.

## Approach

**Phase A: Model view (client only).**
- Segmented switch Model | Pieces | Print over `#modelViewer` (`ModelContainer.vue`).
- Model toolbar: Height / Satellite / Plain / Wireframe. It drives the existing `#viewerColormap`
  and `#viewerWireframe` controls, so More › 3D view stays in step.
- Colour bar: the active ramp from `model-viewer.js::_elevColor`, labelled with the mesh's min and
  max height in mm (the preview z range) and three ticks.

**Phase B: Pieces view.**
- Server: the city and terrain puzzle jobs also write the pieces as one `.parts` file
  (`numpy2stl.io.write_parts_file`, one part per piece key `r<row>c<col>`), kept on the task as
  `pieces_path` and served by `GET /api/export/pieces/{task_id}` (read does not drop the task,
  like `model-parts`).
- Client: entering Pieces with no pieces offers "Split now" (runs the same export job as the
  download, with the current settings; progress in the view). It then loads the pieces with
  `city-fullmodel.js::parseModelParts`, one mesh and colour per piece.
- Piece list overlay: one switch per piece, plus All / None, and an Explode slider (pieces moved
  out from the centre). Clicking a piece in the view isolates it. Footprint and height per piece
  are shown in the list.
- The job's zip stays downloadable from the same task, so a split is not run twice.

**Phase C: Print view.**
- Server: `POST /api/print/slice` {task_id, piece or "model"} runs CuraEngine
  (`C:\Program Files\UltiMaker Cura 5.12.1\CuraEngine.exe`, overridable with `MAP2STL_CURA_DIR`)
  as a job, with the Ender-3 definition and the explicit settings listed in
  `docs/decisions/mesh-pipeline.md` (the CLI does not evaluate formulas). It returns gcode,
  "Print time (s)" and filament from CuraEngine's output.
- Client: a G-code parser (layers by Z; extrude versus travel moves) draws layers as line segments,
  with a layer slider, a "show travel" switch, and the time, filament and layer count.
- "Open in Cura": `POST /api/print/open-in-cura` writes the model or the chosen piece as 3MF to
  `exports/cura/` and starts `UltiMaker-Cura.exe <file>` with Popen (local server only; it
  answers 501 when Cura is not found).

## Target files

`vue/components/views/ModelContainer.vue` (switch, toolbar, overlays),
`modules/export/model-viewer.js` (colour bar data, piece meshes, explode, isolate),
`modules/export/gcode-view.js` (new: parser and layer drawing),
`app/server/core/export/export_tasks.py`, `app/server/core/export/city_model_task.py`,
`app/server/core/export/export.py`, `app/server/core/export/puzzle.py` (pieces `.parts`),
`app/server/core/export/slicer.py` (new: CuraEngine and Cura launch), `app/server/routers/export.py`
or a new `routers/print.py`, with tests for each.

## Success

- Model: switching the style recolours without a rebuild; the colour bar matches the preview's
  z range.
- Pieces: on Breckenridge 3 × 3, nine pieces load, each switchable, and their union matches the
  model's footprint.
- Print: one piece slices, and the viewer shows its layers with a time within 5% of CuraEngine's;
  Open in Cura opens the Cura app with that file.

## Risks

- Slicing a 210 mm piece may take minutes: it runs as a job with progress, and a whole model larger
  than the bed is sliced per piece only.
- G-code for a large piece can be 50–100 MB: draw only the layers around the slider, and decimate
  moves shorter than 0.2 mm.
- Three.js r128 has no line-width control, so layers are drawn as thin lines.

## Progress

- 2026-12-05 A: toolbar and colour bar (60d39a4). The colour range covers the top surface only
  (`modules/export/top-range.js`): the solid preview's floor at z=0 had stretched it to 0 mm.
- 2026-12-05 B: Breckenridge 3 × 3 splits in 26.8 s; nine pieces load (keys are 0-based, `r0c0`),
  each switchable, with explode and isolate. The Download button reuses the finished split task
  while the settings are unchanged. Not done: the camera does not refit after an explode; piece
  meshes ignore the Wireframe and Normals switches.
- 2026-12-05 Model: "Plain" became "Layers" (one palette colour per layer, legend with
  switches), and Height colours every part of the finished model on one scale.
- 2026-12-05 C: Breckenridge piece r1c2 (190 x 206 x 36 mm) sliced in about 2 min with the
  installed CuraEngine 5.12.1: 178 layers, 22 h 59 min, 84.2 m / 251 g. Open in Cura wrote
  `exports/cura/Breckenridge_city_r1c2.3mf` and started the Cura app. Not done: the 5% time
  match against the Cura GUI; G-code parsing runs on the main thread (no worker).
- 2026-12-05 C: the slicer now uses Cura's own Ender-3 V3 SE profile, resolved from the
  definition chain (`core/export/cura_settings.py`, 728 settings, 339 formulas) instead of the Ender-3
  Pro hand list (f5a687b). r1c2: 20 h 04 min, 97.8 m / 292 g. Every print probes first (G29).
  Open: acceleration stays at Cura's 500 mm/s² (the printer does 2500); the Cura app itself has
  only a stock Ender-3 Pro machine, so Open in Cura fails until a V3 SE is added there.
- 2026-12-05 Compared with the user's own Cura 4.8 file `Cities_/Philadelphia/CE3_Philly_1_4.gcode`
  (object 19 of `Philadelphia_XL_CUT_16Pieces.3mf`, custom profile "Maps_fast": 0.3 mm adaptive,
  10% grid, 3 top / 0 bottom, support, 220/80 C). Cura 4.8: 6.1 h, 18.9 m, 123 layers. Ours,
  default V3 SE: 6.8 h, 42.8 m, 169 layers. Ours with Maps_fast as overrides: 122 layers (same z
  steps) but 9.7 h and 27.8 m: 8.2 m of support against Cura's 0.5 m, and infill runs at 30 mm/s
  in layers 20-50 (cause not found). Support used to crash the engine
  (`slicer.py::ALWAYS_SEND`, fixed). The Cura app now has an Ender-3 V3 SE machine (wizard).
