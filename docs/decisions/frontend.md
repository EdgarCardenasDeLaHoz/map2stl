# Frontend

Choices about the browser client: framework, state ownership, layer toggles, map overlays and layout
rules. Related: [composite.md](composite.md), [trails.md](trails.md).

### 2026-12-12 — A layer is never fetched coarser than the terrain
- **Decision:** satellite, water, land cover and trails fetch at `max(own resolution, #paramDim)`, capped at 2000 (`ui-helpers.js::layerResolution`). "Own resolution" in the Edit panel only means finer than the terrain.
- **Why:** user: "for the most part layers, should be the same resolution as the terrain if not more resolved". Granada's saved satellite resolution of 600 px gave 4.6 m pixels under a 1000 px (2.8 m) terrain; the follow-Detail rule only moved values that equalled the old Detail, so saved or default 600s stayed behind.
- **Rejected:** rewriting saved region settings to the terrain's value — the max at fetch time fixes every region without a migration.
- **Supersedes / superseded by:** refines the 2026-10-04 "layers follow Detail unless overridden" rule.

### 2026-12-11 — Layers rail is compact, and the eye (view) is separate from the switch (model)
- **Decision:** rows are ~36 px (tile 26 px, 11 px subtitle, dividers after Canvas and before Final height, rail 296 px). Each row has an eye (map visibility only, `setPreviewVisible`) and, for Rivers & lakes, Buildings & roads, Satellite and Trails, a switch (the print only, `setInModel`). Borders, Land cover, Final height, Import layer and Terrain have the eye alone (`EditLayer.viewOnly`); Canvas neither. Switching a layer on also shows it; after that they are independent. Mixed states read "In the model · hidden on map" and "Shown · not in the model". Visibility of the four switchable layers is saved with the region (`SAVED_VISIBILITY`), and a hide by the eye is remembered (`getHiddenLayers`) so the terrain's "show what prints" pass leaves it hidden.
- **Why:** user 2026-12-11: toggling a layer to view a render of it should be decoupled from toggling its contribution to final height. Compact so all 10 rows and the footer fit an 820 px window.
- **Rejected:** one control doing both (the old `toggle`) — hiding a render silently dropped the layer from the print.
- **Supersedes / superseded by:** —
- **Source:** user 2026-12-11; mockup `claude/mockups/2026-12-11-compact-layers/compact-c.png` and `compact-c-hidden.png`.

### 2026-12-06 — Cities are a region category, tagged by hand
- **Decision:** the Category select gains "🏙 Cities", backed by a manual `city` region tag (same tag columns as ski). Tagged: Philadelphia, Granada, Cartagena, the five `*_eval` cities, BarcelonaEixample, Miami, FL, Miami, FL (2) and SanFranciso.
- **Why:** user, 2026-12-06: "add another region catagory called cities, this should include all the cities we have". Only three rows had the old `city` column set; the tag makes the category editable from the Edit tags row like ski.
- **Rejected:** auto-detection by size or by the `city` column — too few rows carry the column, and size alone also catches ski resorts. Regions named after a city but covering its surroundings (San Fran 66 × 83 km, Medellin 110 km, StatenIsland, Wiss) were left untagged.
- **Supersedes / superseded by:** —

### 2026-12-06 — Printed flag comes from scanning Final3mf, shown as a badge only
- **Decision:** a region is "printed" when a `.3mf`/`.stl`/`.gcode` in `3D Maps/Final3mf` (or the folders in env `MAP2STL_PRINTED_DIRS`) has a stem equal to the region name plus known variant suffixes (`_RTP`, trailing digits, Final, Emboss, Cut, Base, Turned, -uncut, _Split); case and separators are ignored, the longest region name wins (`SnowbirdAlta` is not `Snowbird`, `Killington Small` is not `Killington`). Footprint and height come from the 3MF build (streamed, build-item transforms and unit applied). `GET /api/regions/printed` serves it; the chip shows in the Explore row, the Category select and beside the header's region pill. The header chip turns amber "Printed · differs" when the current longest side differs from the printed one by more than 2 % or the footprint aspect by more than 3 %. List rows always show plain "Printed" (their settings are not loaded, and a list chip would go stale as the user edits). G-code tile folders count too: each `3D Maps/Map_files/<folder>` holding `.gcode` (any depth; env `MAP2STL_GCODE_DIRS`) is one entry for the region named like the folder, with `FOLDER_ALIASES` for NorthNJ → North Jersey and Ibera → Iberia (user, 2026-12-06: "use the gcode in map_files/*/*gcode to populate the printed list"). Folders with no region (Africa, alps, Antillas_38deg, Antwerpen, Barranquilla, carbe, GreatLakes, Lagoon, UK) are reported as unmatched rather than guessed.
- **Why:** user had already printed ~60 models and wanted to see which regions they cover and when a rebuild would not match; choices: scan existing files (no hand-kept list), badge only (no banner, no blocking), list and header.
- **Rejected:** a `printed` column or config.json list — to maintain by hand and drifts from the files. A banner or blocking export — the user asked for a badge. Comparing orientation — some prints are deliberately turned, so aspect is short side over long side.
- **Supersedes / superseded by:** —
- **Source:** mockups `claude/mockups/2026-12-06-printed-flag/`.

### 2026-12-06 — Regions carry tags; Explore filters by category, and ski areas are found from OSM pistes
- **Decision:** regions get `tags`, `tags_auto` and `tags_removed` (JSON columns in data.db's `regions` table, added by `app/server/core/storage/db.py::_migrate_regions`). Explore has a Category select beside the continent select (All / Ski areas / Untagged) that filters the list, the map boxes and the "In view" count; search matches name, description and tags. "Find ski areas" (header "?" menu > Region tags) checks regions with a diagonal up to 50 km: a cached trails answer first, else an Overpass `out count` of `piste:type` ways and relations, ski at 3 or more (`app/server/core/storage/region_tags.py`). A tag the user removes goes to `tags_removed` and is never re-added.
- **Why:** user asked to filter the Explore page for ski areas; form answers "Auto + editable", "Category select", search on descriptions and tags, tags in a data.db column, detection on demand under 50 km. The app has no Settings screen, so the tool sits in the header menu beside Keys and Diagnostics.
- **Rejected:** a sidecar JSON for tags — tags would not travel with region export/import. Detection at startup — dozens of Overpass queries for every new region set. Checking regions over 50 km — a country-sized box always has pistes somewhere and one count query can time out.
- **Supersedes / superseded by:** —
- **Source:** mockups `claude/mockups/2026-12-06-ski-filter/`.

### 2026-12-05 — Extrude's panel is grouped cards with drill-ins; "More" opens one section at a time
- **Decision:** the Extrude panel is Printed size (one fit line, with Fit bed / Split links),
  Size, Pieces (grid, cut lines, Joints drill-in, lay out on plates), Layers (city boxes: one row
  per layer with a summary, drill-in for mode and amount; Buildings lists its four sub-layers),
  Download, and a "More" card whose rows open their section in place, one at a time, all closed
  at start (`stores/uiMode.ts::openOnly`). City layers and puzzle details are no longer optional
  tools. Every control id stays in the DOM (drill-ins use `v-show`); buttons that drive a real
  control dispatch a bubbling `change` so the module listeners fire.
- **Why:** user, 2026-12-01: "clean up the menu on the right of the extrude"; named duplicated
  controls (three size warnings), too long with everything open, a cluttered layers table, and
  poor grouping. Mockup `docs/mockups/extrude-panel-cleanup.png`, approved 2026-12-05.
- **Rejected:** keeping the "More settings" switch list — several sections open at once made the
  panel long, and the list repeated the section titles under it.
- **Supersedes / superseded by:** supersedes the Extrude half of [2026-10-02 — Page settings live
  in the page's right-hand panel](#2026-10-02--page-settings-live-in-the-pages-right-hand-panel-no-mode-help-is-a-header-menu).
- **Source:** [F-EXTRUDEPANEL](../plans/done/F-EXTRUDEPANEL-extrude-panel-cleanup.md)

### 2026-12-11 — The Final height layer is on by default and its grid is cached on disk
- **Decision:** `FinalHeight` starts active, and a region whose saved `view.layers.visible` has no `FinalHeight` key gets it on (`stacked-layers.js::applyLayerStackState`); its visibility is now saved with the region (`layer-stack-state.js::SAVED_VISIBILITY`), so an explicit "off" stays off. `final-height.js` fetches on `DEM_LOADED` without a click. The server stores each clean result at `CACHE_ROOT/terrain_height/<sha256>.json.gz`, keyed by the normalized request body plus `CACHE_VERSION`, newest 60 kept; a result with "Canopy skipped" is not stored. Stack order is unchanged.
- **Why:** user, 2026-12-11: "the Final height layer should compute the final height and show it by default, it should also cache it." The grid is recomputed through the whole terrain stage on every region open otherwise.
- **Rejected:** a client-only cache — lost on reload and not shared across sessions. Caching canopy-skipped results — an outage would stick until the version bumps.
- **Supersedes / superseded by:** refines "off by default, never autoloaded" in the 2026-12-01 entry below.
- **Source:** user request 2026-12-11

### 2026-12-01 — The Edit tab shows the printed terrain height as a view-only "Final height" layer from the server
- **Decision:** the "Final height" row draws the float32 mm grid the printed terrain is built
  from, computed by the server (`app/server/core/export/terrain_height.py::terrain_height`, `POST
  /api/export/terrain-height`) from the same body as the city export: water subtraction, raster
  river carve, sea cap, plus the tree canopy when Trees is on. Buildings and roads are not drawn.
  It is off by default, never autoloaded, and switching it on by hand raises it to the top of the
  stack (`stacked-layers.js::RAISE_ON_SHOW`), because under Land cover or Satellite it was hidden
  and looked broken. A settings panel with content in only one tab shows no tab bar.
- **Why:** user asked (2026-12-01) to see "what the heightmap of the composite layer is"; the
  browser-side composite canvas is not what the mesh export uses, so only the server's grid is
  honest. On Breckenridge: 600 × 550 cells, 10.0–87.6 mm; trees raise 14 % of cells by up to 1.5 mm.
- **Rejected:** redrawing the browser composite (`#layerCompositeDemCanvas`): it skips the carve,
  sea cap and canopy. Rasterising buildings and roads into it: they are separate solids.
- **Supersedes / superseded by:** —
- **Source:** [plans/done/F-FINALHEIGHT-final-height-layer.md](../plans/done/F-FINALHEIGHT-final-height-layer.md)

### 2026-12-01 — The Extrude size control is the model's longest side, typed or slid
- **Decision:** "Width" became "Max size": a number input and a slider that set the longest side
  (width or depth) in mm, written to `#mmPerPixel`
  (`app/client/static/js/vue/components/views/ModelContainer.vue::onWidthChange`).
- **Why:** user, 2026-12-01: "width should be max width and correspond to the maximum of the
  dimensions and also be input". A region taller than wide came out deeper than the bed.
- **Rejected:** separate width and depth fields: the aspect ratio is fixed by the region.
- **Supersedes / superseded by:** —

### 2026-12-01 — Edit view rotation is display-only: a CSS transform on the stack, snapped to 15°
- **Decision:** the Edit tab's 2D map can be turned (`#viewRotateControl`: a compass dial, a slider,
  the angle in degrees, "Reset north"). `#layersStack` gets `rotate(θ) scale(fit)` about its
  centre (`app/client/static/js/modules/layers/view-rotation.js::applyViewRotation`); the scale
  keeps the turned box inside its footprint. Drag and slider snap to multiples of 15°, Shift gives
  any whole degree. The angle is `appState.viewRotation` (Pinia) plus localStorage per viewer.
  The model, the exports and the server never see it.
- **Why:** user asked to rotate the canvas; chose "2D Edit view only", "free angle with 15° snap"
  and a reset button. A CSS transform leaves every canvas drawing routine untouched; only code
  that turns a pointer into stack pixels (`view-rotation.js::stackPoint`: hover readout, pan,
  wheel zoom, building pick in `city-overlay.js`) or reads the stack's size
  (`view-rotation.js::stackLayoutRect`) changed, because a rotated element's
  `getBoundingClientRect()` is the bounding box of the turned shape.
- **Rejected:** rotating inside the draw code — every layer, the grid and the city worker would
  need a rotated projection; rotating the model/export — not asked, and prints stay north-up.
- **Supersedes / superseded by:** —
- **Source:** user request 2026-12-01.

### 2026-11-21 — Edit and Extrude are Vue pages as mocked; 22 dead or hidden controls go; Street View heights get a card and a colour mode
- **Decision:** the Edit and Extrude pages follow the approved mockups (`claude/mockups/2026-11-21-edit-extrude-vue`).
  - Edit: the layer settings are iOS-style rows (`dem/LayerSettings.vue`), the Area strip is one collapsed line (`dem/DemContainer.vue`, `#demInfoHandle`, `#bboxEditor`), and the JSON editor lives in `? > Diagnostics > Settings as JSON`.
  - Extrude: cards for Download, Building heights and the optional tools. While a model builds the Download button looks dimmed (`_setExportButtonsEnabled`).
  - Removed (dead, hidden or duplicated): E117, E147, E148, E162, E164, E165, E179 (reworded), E213-E216, E224-E226, X005, X018, X028, X029, X215, X223, X224, X238. Kept on purpose: the JSON editor, and the city-fetch Cancel (now visible in the Fetch tab).
- **Street View heights** (`city2stl/panorama_heights.py`) appear in two places: the Extrude "Building heights" card (`views/BuildingHeightsCard.vue`: use them, which report, include single readings) and the Tools page (`HeightsPage.vue`). The request carries `panorama_heights` ("auto", "off" or report names).
  - The server has no tier filter, so "Include single readings: off" is client-side (`modules/layers/pano-heights.js::withoutSingles`). The preview restores the OSM height and sets `height_single_off`. The export pins those buildings as `user_override` so the server keeps the OSM value.
  - The viewer colours buildings by height source (`model-viewer.js`, vertex colours from `city-quickview.js::buildingPrisms`), with a legend and a hover card (`views/ViewerHeights.vue`, `_hoverBuilding`), plus "Reset view" and "Colours" quick buttons.
- **Why:** the mockups were approved with the removals listed in their inventory; a hidden control that nothing reads is a trap for the next session. Hidden legacy sections that still carried information (fetch progress, DEM sampling, warnings, hydrology legend) became visible pieces once their ids moved into the store. Street View heights otherwise reach the model with no way to see or switch them.
- **Not done:** the hidden `#legacyControls` holder (hundreds of ids the modules read by `getElementById`) stays, so the bridge is not gone. Open: the trails legend (E221), composite histograms and stats (E222/E223), and the print-size proxy (`#printDimensions`).

### 2026-11-13 — The Explore page is Vue; the legacy JS keeps only the bridge Edit and Extrude read
- **Decision:** the region list, wide table, region editor, Map menu, Globe and Leaflet map of the
  Explore page are Vue components (`app/client/static/js/vue/explore/`,
  `vue/components/sidebar/SidebarPanel.vue`, `vue/components/views/MapContainer.vue`). One "..." menu
  (`explore/RegionsMenu.vue`) holds Export / Import / Show boxes / Wide table / Hide panel. Notes
  live on the server region record (`app/server/routers/regions.py::get_region_notes`,
  `explore/notesMigration.ts` uploads a leftover localStorage note once). The print bed only sets the
  aspect of the dashed new-region box (`modules/map/bed-preference.js::bedAspect`). The three hidden
  floating toggles are gone; the same controls are in the Map menu (`explore/MapMenu.vue`). The globe
  puts markers where the texture says (`explore/globeMath.ts::latLngToVec`).
- **Header:** `layout/MainHeader.vue` is the flat header of the approved mockups (01/09): brand, a
  region context pill (always shown; click returns to Explore), the stepper as plain text where the
  current page is a pill, a done step gets a green check and the next step a blue underline, then
  Tools, a "Saved" status and the help menu. Every stepper capability stays (tab switching, step
  state, `#saveSettingsStatus`). Under 480 px the brand and save text are hidden so nothing overflows.
- **Why:** F-UNIFY Phase 6, page 1. Edit and Extrude still read `appState` fields, the
  REGION_SELECTED / BBOX_CHANGED / VIEW_CHANGED events and globals such as `getMap`,
  `selectCoordinate`, `newRegion.*`, so those stay. Anything the raw-served `modules/**` imports must
  stay plain `.js` (the static server serves `static/` before `dist/`; a `.ts` import 404s).
- **Rejected:** an Edit-side REGION_SELECTED listener (Edit keeps `selectCoordinate`'s reset); a bed
  control on Explore; keeping the legacy globe (markers were mirrored on a textured sphere).
- **Supersedes / superseded by:** —
- **Source:** [F-UNIFY](../plans/active/F-UNIFY-one-app.md) Phase 6,
  [inventory](../plans/active/F-UNIFY-phase6-explore-inventory.md).

### 2026-10-23 — The satellite image drapes the finished model's ground parts; steep faces stay soil colour
- **Decision:** with Colours = Satellite image, the City Model's terrain, roads, railways, trails
  and green take the image through planar top-down UVs (`city-fullmodel.js::satelliteUVs`).
  Faces steeper than 60° (the block's side walls, cliffs) get a plain soil colour
  (`city-fullmodel.js::splitFacesBySlope`). Buildings keep their colour unless the new
  "Satellite image on roofs" switch is on (default off); water and trees stay plain.
- **Why:** the PNG mockup (`claude/mockups/2026-10-23-satparts-plinth/01`) showed planar UVs
  smearing the image down the block's steep edge; the user chose soil colour over the smear and
  over triplanar mapping. Roofs default off because roofs in the image lean and carry shadows.
- **Rejected:** triplanar projection — more shader work for walls nobody reads as photo;
  accepting the smear — stretched pixels on every edge.
- **Supersedes / superseded by:** —
- **Source:** [F-VIEW-SATPARTS](../plans/active/F-VIEW-SATPARTS-satellite-on-model-parts.md), T49.

### 2026-10-14 — Every Edit-map grid starts on, and a true lat/lon grid shows the projection's distortion
- **Decision:** the Edit map has three grids, all on by default (server
  `app/server/routers/settings.py::get_default_settings` `view.pixel_grid_show`,
  `view.real_grid_show`; page markup; Explore's grid in `map-globe.js` too). A region saved
  with a grid off keeps it off (`app/client/static/js/modules/ui/presets.js`, `?? true` only when
  the key is missing). The new true grid (`#showRealGrid`, amber) draws real meridians and
  parallels through the region's projection
  (`app/client/static/js/modules/dem/graticule.js::graticuleLines`, mirroring
  `geo2stl/projections.py`), labelled on the map, about eight lines across what is on screen.
  The straight grid is now laid on the height map's letterbox (`appState.demLayout`) with
  parallels at the projection's true rows, and the Explore overlay shares the same mapping
  (`dem-gridlines.js::drawGridlinesOverlay` via `projectedFrac`, which adds sinusoidal's
  widest-row scale and the maintain-dimensions case it lacked).
- **Why:** the user: "Add a grid option that maps the real grid to show the distortion in the
  projection, have all grids be default on". The straight grid spanned the whole canvas, so its
  labels missed the terrain. Mockup `Code/claude/mockups/2026-10-14-true-grid/grid.png`.
- **Rejected:** bending the straight grid itself (it is the reference the distortion is read
  against); a fixed degree step (Europa needs 10°, a city block 0.005°). Note: with Cosine and a
  true-shape canvas (the default) the true grid lands on the straight one, since that projection
  is an even resize; the bending shows in Sinusoidal, Cosine/Equidistant with fixed dimensions,
  and as uneven parallel spacing in Mercator-family projections.
- **Supersedes / superseded by:** —

### 2026-10-14 — The Edit Layers rail owns layer visibility, opacity and order
- **Decision:** every row of `app/client/static/js/vue/components/dem/EditLayersPanel.vue` has a
  switch (Terrain included; Canvas none), the selected row shows a compact opacity slider, rows
  drag or move with Alt+Up/Down, and the top of the list is drawn on top (a top canvas
  `#stackViewCanvasTop` in `DemContainer.vue` keeps above-terrain layers visible). Terrain off
  hides it in 2D only, never in print. Layers without a row ride with a host row
  (`app/client/static/js/modules/layers/layer-stack-state.js::COMPANIONS`). Order, opacity and
  visibility are saved per region as `view.layers`
  (`app/client/static/js/modules/layers/stacked-layers.js::getLayerStackState`,
  `applyLayerStackState`). The panels' duplicate "Layer order" and opacity controls are gone.
- **Why:** user request (2026-10-14): one place for what shows and in which order, beginner
  first. Mockup `Code/claude/mockups/2026-10-14-layers-rail/rail.png`.
- **Rejected:** keeping the rack in the settings panel as well (two sources of the same state);
  opacity on every row (crowds the rail); a global, not per-region, order.
- **Supersedes / superseded by:** —

### 2026-10-13 — mm/px is saved per region and starts at 1; an oversize model is split, not shrunk
- **Decision:** `mmPerPixel` is part of each region's saved settings
  (`app/client/static/js/modules/ui/presets.js::collectAllSettings`, `export.mm_per_pixel`,
  default 1.0; a region saved without it loads at 1.0). A new DEM keeps that value; when the
  model is then bigger than the bed, `ModelContainer.vue` turns Split on with the bed's grid.
  Fill bed shrinks the model only when pressed; Reset puts mm/px back to 1.
- **Why:** the user: a 600 px region "SHOULD be set to 1 px per mm so the outsize should be
  600mm". The old load-time fill-bed shrank San Francisco to ~0.35 mm/px. Form answers on
  2026-10-13: "Keep 1 mm/px, auto-split" and "Yes, save per region".
- **Rejected:** fill the bed on every DEM load (old behaviour, guidelines §1.10 reading); warn
  only and leave Split to the user.
- **Supersedes / superseded by:** —

### 2026-10-13 — Extrude defaults are the server's; view modes cover every part
- **Decision:** markup, JS fallbacks and Reset buttons use the server's defaults
  (`app/server/core/export/export_params.py`): base 5 mm, 1.0 mm/px, model height 20 mm, puzzle grid
  3 × 3, city piece 200 mm. Auto-rotate orbits the camera (`model-viewer.js::_orbitBy`) instead of
  turning the terrain mesh. Wireframe and Normals apply to every displayed mesh
  (`_applyViewMode`). City layer edits refresh the quick view at once and rebuild the finished
  model after a 1.5 s debounce (`refreshCityLayers`).
- **Why:** the audit found three different values for four controls, and view modes that missed
  the finished model's parts. User choices on 2026-10-13: "Server values", "Orbit the camera",
  "Auto, debounced".
- **Rejected:** OrbitControls.autoRotate: the page loads three.js core only, so the viewer's
  own orbit code turns the camera; turning meshes, because parts, cut lines and the bed outline
  would drift apart.
- **Supersedes / superseded by:** —
- **Source:** [Extrude audit](../history/audits/AUDIT-2026-10-13-extrude.md)

### 2026-10-13 — The 3D view keeps the model's triangle winding; parts are flat-shaded
- **Decision:** `city-fullmodel.js::toViewerFrame` maps model mm to the viewer frame without
  touching the triangle order, and the finished model's parts use `flatShading: true`
  (`model-viewer.js::_showCityFull`).
- **Why:** (x, y, z) → (x, z, N − y) is a rotation (determinant +1), not a mirror. The old index
  swap turned every part inside out: on Granada every part's signed volume went from positive
  to negative (buildings +31,242 → −31,242), and front-face culling drew each solid's inner
  faces, so buildings read as outlines without roofs. Flat shading because the parts are welded
  solids: averaged normals smeared roof/wall corners into torn-looking shards.
- **Rejected:** `side: THREE.DoubleSide` — hides wrong winding instead of fixing it, and lights
  the inner faces.
- **Supersedes / superseded by:** —
- **Source:** [AUDIT-2026-10-13-extrude](../history/audits/AUDIT-2026-10-13-extrude.md).

### 2026-10-13 — The 3D view draws the model's own terrain part, in muted colours
- **Decision:** once the finished City Model is shown, the preview terrain is hidden and the
  model's `terrain` part is drawn instead, coloured by height with the chosen colormap
  (`model-viewer.js::_heightColors`). Part colours are muted (`city-fullmodel.js::PART_COLORS`;
  terrain desaturated by `TERRAIN_DESAT`, dimmed by `TERRAIN_DIM`). The grid size and bed line
  live in the viewer HUD (`_renderHud`), not as labels over the model.
- **Why:** every layer's walls start below the ground (`city2stl/citymodel/build.py::build_layer`),
  and the preview terrain is not cut by them, so buried wall showed and the two terrains
  z-fought. Saturated colours read as neon under lighting and hid the buildings (user picked
  "Calmer colours" and "Move grid label to HUD").
- **Rejected:** keeping the preview terrain and trimming walls in the client — the export would
  no longer be what the viewer shows.
- **Supersedes / superseded by:** —

### 2026-10-05 — Canvas is the first row of the Layers list; Style and the terrain weight are gone
- **Decision:** Canvas (the whole map and print) is a fixed row at the top of the Layers list
  with the same View / Fetch / Composite tabs (`stores/editLayers.ts::EDIT_LAYERS`,
  `settings/layerGroups.ts::GROUPS` `canvas`). Fetch: Projection, Detail, "Reload all layers
  after a Detail change", Saved presets (advanced: Trim empty edges, Keep the grid size; links:
  clear cache, settings JSON). View: grid, map options, layer order, compare. Composite: Combine
  layers, Preview, Apply. The Canvas group no longer sits above every layer's settings.
  Removed: the one-tap Style setups (City / Mountain / Region / Coast: the row, the Saved
  presets entries, `workflow-presets.js`, `WorkflowPresetBar.vue`) and "Include the terrain" /
  "Terrain weight" (the combined map always takes the terrain at x 1).
- **Why:** user, 2026-10-05, after the mockup `claude/mockups/2026-10-05-canvas-row/canvas.png`:
  Canvas as its own layer, Projection in Fetch; "I dont understand Style", then "Remove it";
  drop the terrain weight (it was a second height control beside Terrain's Height). The
  reload switch's old label ("when the box moves") was wrong: box edits always reload; the
  switch reloads every layer after a Detail change.
- **Rejected:** keeping the setups as Saved presets entries, or renamed "Start from" with a
  description (offered; the user chose removal). The large-region and city guides used them as
  step 2.
- **Supersedes / superseded by:** [2026-10-05 — Projection is a Canvas row](#2026-10-05--projection-is-a-canvas-row)
  and the Canvas-on-top part of [2026-10-05 — Edit settings: Canvas on top](#2026-10-05--edit-settings-canvas-on-top-and-collapsible-the-layers-groups-are-tabs).

### 2026-10-05 — Projection is a Canvas row
- **Decision:** Projection, Trim empty edges and Keep the grid size (advanced) moved from
  Terrain › Fetch to the Canvas group (`settings/layerGroups.ts::CANVAS`), hint "Shapes the map
  and the print, every layer". Canvas now holds what applies under every layer, the print's
  shape included, not only the map view.
- **Why:** user, 2026-10-05: "projection settings should affect all layers, so that should
  probably exist in canvas". It does affect all of them (see
  [terrain-dem › cosine default](terrain-dem.md#2026-10-05--cosine-is-the-default-projection-the-satellite-image-arrives-on-the-dems-grid)).
- **Rejected:** —
- **Supersedes / superseded by:** —

### 2026-10-05 — Edit settings: Canvas on top and collapsible; the layer's groups are tabs
- **Decision:** the right panel starts with Canvas (the map view's rows, the same under every
  layer), folded open or closed with its caption. Below it the selected layer's name, then tabs
  View / Fetch / Composite showing one group at a time
  (`components/dem/LayerSettings.vue`). A tab with nothing in it for this layer is disabled
  (Borders: Composite); the chosen tab stays when another layer is selected, falling back to
  the first tab with content. Tab, fold and "Show advanced" are kept per viewer in
  localStorage (`stores/editPanel.ts`).
- **Why:** user, 2026-10-05: "Have the following tabs on the Top: View, Fetch, Composite.
  Canvas should always on top, make collapsable."
- **Rejected:** Canvas as a fourth tab: the user asked for it above the tabs and always there.
- **Supersedes / superseded by:** the stacked FETCH / VIEW / COMPOSITE / CANVAS groups of the
  2026-10-04 Edit panel entry.

### 2026-10-05 — Edit: every layer listed from the start, in a fixed order
- **Decision:** the Layers panel lists all eight layers at once, in this order: Terrain, Land cover,
  Satellite, Rivers & lakes, Borders, Trails, Buildings & roads, Import layer
  (`stores/editLayers.ts::EDIT_LAYERS`). The "＋ Add layer" button and the `extra` flag are gone;
  "Satellite colour" is "Satellite", "Imported mesh" is "Import layer".
- **Why:** user, 2026-10-05: "show all from start, no need to hide and unhide", with that order.
  A layer that is in the print shows its preview when a terrain loads, trails included now.
- **Rejected:** renaming "Buildings & roads" to "Buildings": the layer switches the roads too.
- **Supersedes / superseded by:** the "+ trails / land cover / imported mesh" part of
  [2026-10-02 — Edit: a layer's switch means "in the print"](#2026-10-02--edit-a-layers-switch-means-in-the-print-server-channels-need-no-apply).

### 2026-10-03 — Extrude builds the finished City Model in the background and shows it in place of the quick view
- **Decision:**
  - After a city preview (box ≤ `CITY_COARSE_MAX_DIAG_KM`),
    `app/client/static/js/modules/export/model-viewer.js::_scheduleFullModel` waits 1.5 s,
    then starts the Download button's own request (`window.cityExportBody`, same body as
    `exportCityModel`).
  - The city task also writes the model's parts (`numpy2stl.io.write_parts_file`),
    served by `/api/export/model-parts/{task_id}`.
  - `_showCityFull` replaces the quick view with every part but the terrain, each in its
    own colour. The preview's terrain stays: it comes from the same terrain stage.
  - Download then hits the model cache: 9.8 s instead of 75 s for Philadelphia.
  - A Download click while that build runs (or is still in its 1.5 s wait) waits for it
    (`window.cityFullModelRun`, `export-handlers.js::exportCityModel`). Granada ran two
    identical builds side by side: 320 s.
- **Why:** user chose "Quick view, then full" (2026-10-02) when Philadelphia showed no
  buildings in 3D. The finished model is what prints: merged roofs, roads, water, green.
- **Rejected:**
  - Replacing the terrain mesh too — the colormap, satellite drape and puzzle preview all
    work on the preview terrain.
  - Reusing the task's zip for the download — the model cache already makes it fast, and a
    download deletes its task.
- **Known cost:**
  - 1.75 M faces for Philadelphia; one 1.4 s main-thread task when the parts arrive.
  - The server build cannot be cancelled: a changed setting starts a new build and the old
    one runs to its end.
- **Supersedes / superseded by:** —

### 2026-10-02 — The 3D preview shows the buildings as a quick view; city data is kept out of Vue's reactivity
- **Decision:**
  - After each terrain preview of a city-sized box, `app/client/static/js/modules/export/model-viewer.js::_updateCityQuickView`
    adds every loaded building as a prism (`city-quickview.js::buildingPrisms`).
  - The prisms use the City Model's rule: top = highest ground under the footprint +
    max(height × `z_mm_per_m` × multiplier, 0.4 mm).
  - The preview returns `scale` for it.
  - `osmCityData` is in `RAW_KEYS` (`vue/main-vue.ts`). The city overlays skip drawing
    while hidden.
- **Why:**
  - User: "the philadelphia region was rendered in 3d without buildings"; chose "Quick view,
    then full".
  - A cold City Model build is 140 s for Philadelphia, so it cannot be the first view.
  - First version: 3.75 s on 40,825 buildings. Fixes: typed arrays (2 s + 0.85 s GC → 0.1 s),
    raw `osmCityData` (the Vue proxy cost ~0.8 s per pass, here and in the city overlay), no
    hidden-overlay re-bake on entering Extrude (0.84 s). Result: 325 ms.
  - The store already said osmCityData was "markRaw — never made deeply reactive"; nothing
    enforced it. `lastDemData` stays reactive: `vmin`/`vmax` change in place (curve editor,
    gridlines).
- **Rejected:** waiting for the City Model build — minutes with nothing shown.
- **Supersedes / superseded by:** —

### 2026-10-02 — Both city overlays draw in the worker and keep their last picture
- **Decision:** `app/client/static/js/modules/layers/city-render.js::_renderViaWorker` draws the
  stacked-layers and the DEM-canvas city overlay in `workers/city-worker.js`. Each view keeps its
  last ImageBitmap keyed by everything that changes its pixels (data version, size, bbox,
  selection, toggles, colours) and repaints it; a render whose key is already being drawn waits
  for it. Feature buffers are copied to the worker, not transferred. The DEM view bakes into
  its own slot (`feat._pxDem`, `city-overlay.js::_prebakeFeatures` `slot`).
- **Why:** end-to-end run on Philadelphia (58 k cached buildings): the Edit page stopped
  responding (screenshot timed out after 60 s). Profile: 100 s of main-thread blocking in
  2 min, 55 s in `_drawFeatPath`. The stack path transferred the buffers and called
  `_invalidateCityCache` after every dispatch, which also emptied the DEM view's cache, so
  every redraw re-baked and redrew all 58 k buildings on the main thread; the two views also
  overwrote each other's `_px`. After: 8 s blocking (the DEM JSON parse is the largest left),
  Philadelphia walk 220 s → 75 s. Transferring also emptied `_px`, so building picking found
  nothing until the next bake.
- **Rejected:** skipping the DEM overlay while `#demImage` is hidden — needs a re-render hook on
  every way the DEM view is shown; the worker path fixes both views.
- **Supersedes / superseded by:** —

### 2026-10-02 — New regions are made on the map: framed search, live size, named in a map card
- **Decision:** picking a searched place frames it at a printable size and suggests a dashed box
  (`region-geometry.js::placeBox`: the place's outline if ≥ 1 km, else a 12 km bed-shaped box), with
  "Make a region here" or "Draw my own" in a map card. While drawing, the box shows its ground size
  and printed size on the bed (`print-scale.js::bedFitMm`). A finished box gets drag handles and a
  card for name (prefilled from the place) and group (your most-used groups as chips); saving
  selects the region. Boxes are drawn in the accent blue, no "Custom region" description is
  stored, the drawing does not linger, Escape cancels drawing or the pending box (it used to clear
  every region box), and the Explore map opens on OpenTopoMap relief (choice remembered).
  Code: `modules/map/new-region.js`, `vue/components/views/NewRegionCard.vue`.
- **Why:** a simulated new region (Mont Blanc, 2026-10-02) took 4 steps and 20+ clicks with 14
  friction points: the search zoomed to street level (7 zoom-outs to frame the massif), no size
  until after saving, the form far from the box, and the saved region not selected. Mockups
  `claude/mockups/2026-10-02-newregion/` approved ("Build as shown"). Checked in the app: search →
  Make a region here → Save selected the region; drawing with a real mouse showed the live size;
  Escape cancelled and kept the other boxes.
- **Rejected:** keeping the sidebar form; region rotation now (user: after this flow, as its own plan).
- **Supersedes / superseded by:** —

### 2026-10-02 — Opening Extrude with a region is the whole job; ✨ Make it printable removed
- **Decision:** opening Extrude when the loaded DEM is not the selected region's loads it with the
  region's own settings (`view-management.js::_ensureDemForExtrude`); the new DEM fills the bed
  and the preview builds, so "pick a region → Extrude" gives a printable model. The ✨ button,
  its Undo banner and its size-based preset choice are gone; presets stay as Edit → Terrain →
  Style.
- **Why:** user asked whether Make it printable could happen by choosing Extrude after picking a
  region, and chose "Extrude loads, no preset" (form, 2026-10-02): nothing changes behind the
  user's back, so no Undo is needed. Checked in the app: Granada → Extrude loaded, built and
  fitted the Ender bed (207 × 209 × 30 mm).
- **Rejected:** a preset for new regions on Extrude; keeping ✨ next to the auto-load.
- **Supersedes / superseded by:** supersedes the ✨ part of "Pages follow the design guidelines;
  Extrude is rebuilt first" (2026-10-01).

### 2026-10-04 — Explore boxes: one colour per region (outline + list swatch), small boxes drawn on top
- **Decision:** each region has a stable colour from a 10-hue palette, picked by its name
  (`region-geometry.js::regionColor`); its box is outlined in it and its list row shows it as a
  swatch (replacing 📍). Only the selected box is tinted (its own colour, 14 %). Boxes are drawn
  largest first (`regionDrawOrder`), and hover or selection no longer brings a box to the front.
- **Why:** user, 2026-10-04: "regions boxes should be rendered with small ones on top so you can
  click on smaller ones when they overlap, introduce colors again, and add the color to the
  table." A selected or hovered large box was brought to the front and took the clicks meant
  for the small boxes inside it.
- **Rejected:** filled palette boxes (2026-10-01: they tinted the map); a single accent for the
  selected box (with per-region colours, thickness + tint marks the selection instead).
- **Supersedes / superseded by:** amends the 2026-10-01 viewport-set entry below (white
  outlines, accent selection).
- **Source:** user request, this session.

### 2026-10-04 — Edit's right panel is the selected layer's Fetch / View / Composite, then Canvas
- **Decision:** with a layer selected on the left, the panel shows only that layer: FETCH, VIEW
  and COMPOSITE groups (one row per setting, per-group Reset, ADVANCED rows behind "Show
  advanced"), then CANVAS (grid, map under the terrain, layer order, compare view), the same
  under every layer. Duplicates merged into one row each (river width, depth, lakes, style
  presets, Reload terrain = Load DEM, colours, opacity, building table; the print's building
  switches and height drive the 2D preview's). Per-layer resolutions follow the terrain's
  Detail unless "Own resolution" is ticked (a number). Rich sections open as one-level
  sub-pages (›). Edit's "More settings" switches are gone; Extrude keeps its own.
- **Why:** user, 2026-10-04: "removing duplicates and organize everything under Fetch, View,
  Composite… make it only appear when the layer is selected on the left"; resolution "a number
  entry and a check box to override the resolution of the DEM. Use this model for every
  layer"; "General settings, like the grid, should be in their own Canvas group". Review:
  237 controls, the same setting under two or three names, four levels deep.
- **Rejected:** keeping subsystem sections regrouped by task (settings of one layer stay spread
  out); a separate Settings sheet (overturns 2026-10-02 below); resolution dropdowns (fixed
  sizes; no way to say "same as the terrain").
- **Supersedes / superseded by:** supersedes the Edit half of the 2026-10-02 entry below.
- **Source:** [F-EDITPANEL](../plans/active/F-EDITPANEL-fetch-view-composite.md)

### 2026-10-02 — Page settings live in the page's right-hand panel; no mode; help is a header menu
- **Note:** Extrude's switch list was replaced on 2026-12-05 (see the entry above, F-EXTRUDEPANEL).
- **Decision:** each page's right-hand panel ends with "More settings": one switch per optional
  section (Edit: Data sources & fetch details, Display, Composite & imports, Settings as JSON;
  Extrude: Vertical & surface, 3D view, City model layers, Puzzle details, Engraving & contours,
  Cross-section, Model score). A switched-on section shows in the same panel under the list
  (`shared/ToolSwitches.vue`, `stores/uiMode.ts`). The Beginner / Custom / Everything mode and
  the separate ⚙ Settings panel are gone; Edit's Fetch / View / Composite tabs became stacked
  sections. Keys, Diagnostics, Guides, Results and the docs are a "?" menu in the header.
- **Why:** user, 2026-10-02: "I prefer settings on the Right and merge it with the current panel
  on the right. I think we can get rid of Mode … that feature should be rethought. Account and
  Help should probably be a button at the top."
- **Rejected:** a left-docked settings panel (earlier the same day); a page-wide mode switch.
- **Supersedes / superseded by:** supersedes the left-docked panel entry below; the mode is on
  the roadmap to rethink.
- **Source:** [F-DESIGN](../plans/active/F-DESIGN-guidelines-redesign.md)

### 2026-10-02 — ⚙ Settings is a panel docked on the left, listing the open page's tools [superseded]
- **Decision:** ⚙ opens (and closes) a 340 px panel docked on the left of the layout that
  pushes the page over, instead of a sheet floating over a dimmed page from the right. It lists
  the mode, the tools of the page that is open (Edit tools on Edit, Extrude tools on Extrude,
  none on Explore) and Account & help. `switchView` now sets `appState.activeView`, which the
  panel reads.
- **Why:** user, 2026-10-02: "settings should not hover, they should be in the panel. Settings
  for Edit should only appear when in Edit mode, Same for Extrude." Overrides the shared
  guidelines' §3 slide-in-from-the-right for map2stl (appendix).
- **Rejected:** the right-hand slide-in over a dimmed page (guidelines §3 default).
- **Supersedes / superseded by:** superseded by "Page settings live in the page's right-hand panel; no mode" (same day).

### 2026-10-02 — Explore: one map menu, a selection card, sizes in the list
- **Decision:** the map's five floating buttons become two in the corner: 🌍 Globe and Map ▾ (the
  existing map-settings panel: style, terrain relief, grid, labels). The selected region gets a
  card at the bottom of the map (size, position, ✎ Edit box, Load DEM ›); ＋ New region moves
  under the region list; the list's "Showing N of M · Show all" line becomes an "In view (N) /
  All (M)" segmented control, and each row shows the box's size. Sizes everywhere (header pill,
  list, card, editor) come from `region-geometry.js::formatBboxDims`.
- **Why:** design guidelines §1.5 (terrain, grid and labels each had two controls, and the grid
  button did not re-sync the menu's checkbox), §2 Manager (details of the selection with its one
  primary action), §1.10 (segmented control for two options). A first cut of the size formatter
  in `print-scale.js` disagreed with the region editor (3,758 vs 3,760 km) because it used
  different metres per degree; the existing geometry module was reused instead.
- **Rejected:** deleting the hidden floating buttons — `map-globe.js` and the listeners keep
  terrain / grid / label state on them by id.
- **Supersedes / superseded by:** —
- **Source:** [F-DESIGN](../plans/active/F-DESIGN-guidelines-redesign.md)

### 2026-10-02 — Edit: a layer's switch means "in the print"; server channels need no Apply
- **Decision:** the Edit page lists the print's layers (Terrain, Rivers & lakes, Buildings &
  roads, Satellite colour, + trails / land cover / imported mesh) with a switch each. A switch
  sets the model flags (composite rivers / lakes / open water; City model layers; satellite
  colour) and shows the matching preview layer. With the composite on and only channels the
  server can build, the layer spec goes with every preview and export, so the browser never
  rewrites the DEM; Apply to DEM stays for land cover, vegetation and trails. Switching water
  off turns the composite off unless land cover or vegetation contributes (weight > 0). The
  region list leaves the Edit page (the header pill switches regions); the debug pixel grid
  starts off; the full Fetch / View / Composite panels are ⚙ tools.
- **Why:** design guidelines §1.5 / §1.6 (no Apply buttons; what you see is what prints) and the
  review's severe items 4–5. Apply replaced `lastDemData.values` with the composite, which the
  next composite then used as its base, so running Apply automatically would have carved the
  rivers twice. Checked in the app 2026-10-02: one switch on Granada put HydroRIVERS + lakes into
  the 3D preview (80,612 faces vs 79,626); off left no composite layers.
- **Rejected:** auto-pressing Apply after each change — compounds the carve (above); keeping the
  region list on Edit — two columns before the canvas, and the pill already says what is open.
- **Follow-up (same day):** the page used to open with the composite and its ESA open-water
  channel on; with the live composite that would have carved 5 m of open water into every
  export. Both now start off, and the carve (composite on, water, rivers, lakes, depths) is saved
  per region (`presets.js` `composite` group; a region without one carves nothing). Checked in
  the app: the switch survives a reload, and another region does not inherit it.
- **Supersedes / superseded by:** —
- **Source:** [F-DESIGN](../plans/active/F-DESIGN-guidelines-redesign.md)

### 2026-10-01 — Pages follow the design guidelines; Extrude is rebuilt first
- **Decision:** adopt the shared `Projects/design-guidelines.md` with the map2stl appendix
  ([../design-guidelines.md](../design-guidelines.md)). Mockup round 1 (layers left, result
  centre, the selection's settings right, everything else in ⚙ Settings with Beginner / Custom /
  Everything) approved as is; build order Extrude → Edit → Explore. Tabs keep the names Explore /
  Edit / Extrude. Default printer bed is **Ender 220 × 220** (was "Prusa 250 × 210").
  "✨ Make it printable" does the full job: pick the preset (City for a small box with buildings,
  otherwise Mountain / Region), load the DEM and layers, size the model to fill the bed, build it,
  open Extrude, and offer Undo.
- **Why:** user choices in the mockup form, 2026-10-01. The default model was 797 × 802 mm on a
  250 × 210 bed ([review](../history/audits/design-review-2026-10-01.md), severe 2); Extrude
  fixes that with the least code.
- **Rejected:** renaming tabs to Area / Layers / Print (user kept the known names); a magic button
  that only resizes, or asks first (user chose the full job).
- **Supersedes / superseded by:** —
- **Source:** [F-DESIGN](../plans/active/F-DESIGN-guidelines-redesign.md)

### 2026-10-01 — Explore map draws a viewport set of ≤ 20 outlined region boxes, shared with the list
- **Decision:** saved-region boxes are outlines (1.5 px, white 55 % over a dark halo, no visible
  fill); selected = accent `#4a9eff`, 3 px, fill 0.08; hover brightens and shows the name. Only the
  viewport set is drawn: regions that intersect the view **and** fit in it, largest first, ≤ 20,
  plus the selected one (`viewport-regions.js::selectViewportRegions`). The sidebar list shows the
  same set; a search, or "Show all", lists every region while the map keeps the viewport set.
- **Why:** 125 filled, palette-coloured boxes overlapped and big ones tinted everything
  (SierraNevada over Granada). One pure helper used by map and list keeps them from drifting.
  "Show all" leaves the map alone because drawing all 125 boxes is the clutter being removed; a
  listed region's box still appears while its row is hovered.
- **Rejected:** fading boxes > 4× the view area (first cut this session) — still drew every box
  that fit, so the world view stayed cluttered; replaced by the user's viewport-set rule.
- **Supersedes / superseded by:** —

### 2026-10-01 — Regions are renamed through PUT /api/regions/{name}, edited in the sidebar editor
- **Decision:** a body `name` different from the path renames the region (copy row, repoint
  `region_settings` / `region_landmarks`, delete old; 409 on a clash). The row's ✎ button opens
  `SidebarEditView.vue` (name, group, bounds with size readout, delete, notes); the 📝 notes icon
  and `RegionNotesModal.vue` are gone (the usage log showed the icon was never clicked).
- **Why:** there was no way to rename; the editor view existed but nothing opened it. The child
  tables' FKs have no ON UPDATE action, so an in-place `UPDATE regions SET name` fails.
- **Rejected:** a separate `/rename` route — the PUT already carries `name`, and the SDK always
  sends the current name, so no caller changes meaning.
- **Supersedes / superseded by:** —

### 2026-10-01 — Edit-tab panels: Fetch = data, View = display, Composite = 3D render
- **Decision:** each Edit-tab control lives in the sub-tab that matches what it changes.
  - **Fetch:** data settings that affect everything: sources, resolutions, projection, which
    rivers exist (HydroRIVERS min order, width).
  - **View:** display only: colormaps, colour modes (hydrology by depth / Strahler order),
    overlays, gridlines, layer visibility.
  - **Composite:** only what the 3D render does with the data: cut depths (river Depth ×,
    lakes, roads, water subtraction), heights and scales (buildings, trails relief), weights.
  - One control per setting: no duplicates across panels (river source, min order and width
    were in both Fetch and Composite).
  - The hydrology preview is the print carve (`/api/terrain/hydrology` with `dem_source`), so
    its settings are the export's.
- **Why:** user, 2026-10-01: "Fetch should handle the details of settings that effect all
  things, View should handle settings that are only related to visualization, Composite should
  handle only settings that refer to rendering to 3D, like cut depth of rivers."
  - An audit found depth and scale settings in Fetch, colormaps in Fetch and Composite, and
    river settings duplicated in two panels.
- **How to apply:** when adding a control, put it by this rule. Keep the element id when
  moving one; modules read controls by id.
- **Rejected:** keeping mesh import and plate registration out of Composite — user chose to
  leave them in Composite for now.
- **Supersedes / superseded by:** —

### 2026-09-26 — Standardise on Vue and retire v2
- **Decision:** one frontend, Vue. The Svelte `v2/` probe is retired (deleted 2026-09-27); its
  good ideas are ported into v1 one at a time (F-DEMID DEM handle first, then F-FE1 steps).
- **Why:**
  - Vue already renders the whole live shell: 31 components with Pinia, PrimeVue, TypeScript,
    ESLint/Vite/vitest in place. v2 had 9 Svelte components.
  - Svelte would mean rewriting all 31 Vue components *and* the 22.6k lines of vanilla JS; Vue means
    moving the vanilla code behind components and stores.
  - v2's real value was backend/data-model design (DEM handle, typed settings, cancel, pushed
    progress, settings versioning), which ports regardless of UI framework.
  - The riskiest coupling was the DEM cache-key handshake ("Missing DEM data"), so the DEM handle
    shipped first: `app/server/core/dem/dem_store.py`, `/api/terrain/dem` returns `dem_id`.
- **Rejected:** Svelte / keep v2 — 4x the rewrite for no backend gain; merging v2 wholesale — it
  exposed 15 of 58 routes and could not write a region.
- **Supersedes / superseded by:** supersedes [v2 second implementation](#2026-08-26--v2-a-second-implementation-of-the-render-pipeline-superseded)
  and [v2 is a design probe](#2026-09-04--v2-is-a-design-probe-not-a-migration-target-superseded);
  answers the "Vue commit-or-drop" call left open in [the UI pass](#2026-08-26--ui-pass-left-three-design-calls-open).
- **Source:** claude/memory-bank/activeContext.md 2026-09-26/27; [F-FE1 plan](../plans/active/F-FE1-vue-consolidation.md)

### 2026-09-05 — Occasionally needed chrome hides behind a peek, not a toggle
- **Decision:** the bbox bar shows a 14 px peek and reveals on hover, `:focus-within`, while its
  mini-map is open, and when pinned. Apply the same shape (peek, hover, focus-within, pin) to any
  future chrome in this class.
- **Why:** read too often for a collapse button, too rarely to justify 57 px of permanent height.
  Focus-within and pin are required — hover alone makes the bar keyboard-unreachable and unusable
  while typing coordinates.
- **Rejected:** a collapse toggle — would be clicked constantly.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-05 entry

### 2026-09-04 — A setup function that re-runs must bind idempotently
- **Decision:** guard the element with a dataset flag before `addEventListener` in any setup that
  re-runs (`setupDemSubtabs` runs at init and on every Edit-view entry); prefer an explicit boolean
  argument over a bare toggle where the control means one direction.
- **Why:** `addEventListener` does not deduplicate fresh closures; with an even listener count a
  toggle opens and closes on one click and reads as dead — the bug appeared or vanished depending
  on how often the user had entered the Edit view.
- **Rejected:** —
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-04 entry; `app/client/static/js/modules/ui/view-management.js`

### 2026-09-04 — v2 is a design probe, not a migration target [superseded]
- **Decision:** never merge v2 (15 routes vs v1's 58, read-only on `data.db`); port specific ideas.
  Its advantage was one-way dataflow plus typed field paths; portable list: throwing `request()`,
  non-auto-hiding errors, disabled-reason titles, source fallback, stay dirty on failed save,
  `schemaVersion`, SSE progress, pre-render size readout.
- **Why:** building v2 found v1 defects — inert vertical exaggeration (cancels through min-max
  normalisation), partial region saves wiping settings, two resolutions of `STRM_H5_ROOT`,
  degenerate DEM returning 200.
- **Supersedes / superseded by:** superseded by [Standardise on Vue](#2026-09-26--standardise-on-vue-and-retire-v2)
- **Source:** decisions.md 2026-09-04 entry

### 2026-08-30 — Raster overlays are resampled to Mercator before they touch the map
- **Decision:** any `L.imageOverlay` image must already be Web Mercator; resample next to where the
  image loads, output height `width * mercatorRange / lonSpanRadians`. Basemap-like rasters go in
  their own pane between tiles (z 200) and vectors (z 400).
- **Why:** Leaflet only stretches linearly between the projected bounds, so an equirectangular
  raster is off by ~21 degrees at 30-45N. The fallback path was right and the cached primary path
  was not, so the bug showed in normal use.
- **Also:** when a feature has several controls, every handler mirrors the whole set by assignment
  (never by dispatching change events, which loop).
- **Rejected:** default `overlayPane` — covers every vector on the map.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-30 entry

### 2026-08-30 — Vue owns the sidebar mode and nothing else touches its DOM
- **Decision:** `SidebarPanel.vue` publishes `window.setSidebarMode(mode)`; non-Vue code calls it
  and never writes the sidebar's classes or button text. One control per intent (width, hide)
  instead of a three-state cycle; reopen restores the previous width. Flex headers in
  `overflow: hidden` panels wrap and ellipsise the title.
- **Why:** three call sites wrote the nodes by hand with three label vocabularies; the component
  re-renders from a store they never updated, so the hand-written side loses silently.
  `document.elementFromPoint` proved a clipped button was covered by the page header.
- **Rejected:** a single cycling button — makes one intent a two-click detour.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-30 entry; `app/client/static/js/vue/components/sidebar/SidebarPanel.vue`

### 2026-08-28 — One helper owns appState.boundingBox
- **Decision:** anything that changes the viewed area calls `window.setBboxRectangle(n, s, e, w)`;
  it updates in place when a rectangle exists (inputs call it per keystroke).
- **Why:** the input fields are display, `appState.boundingBox` is what every fetch reads;
  `selectCoordinate` updated only the fields, so UI and data disagreed with no error. General form:
  state with several representations has exactly one writer.
- **Rejected:** hand-rolled remove/create/add sequences (three copies existed).
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-28 entry; `app/client/static/js/modules/map/bbox-panel.js::setBboxRectangle`

### 2026-08-28 — Layers fetch their own data when switched on
- **Decision:** a `LAYER_AUTOLOAD` registry of `{ready, load}` per layer (Dem, WaterHydrology,
  Sat, SatImg, CityRaster, CityOverlay, Trails); load fires un-awaited after the UI sync.
  `loadAllLayers` uses `Promise.allSettled`; loaders self-activate only when asked
  (`loadTrails({activate})`).
- **Why:** an empty pane on toggle hid the separate load button; two hardcoded exceptions skipped
  UI sync; one flaky source (Overpass 500s) must not discard layers that arrived.
- **Rejected:** autoloading MeshImport (user file) and CompositeDem (built from loaded layers);
  `Promise.all`.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-28 entry; `app/client/static/js/modules/layers/stacked-layers.js::LAYER_AUTOLOAD`

### 2026-08-28 — A collapse rule zeroes min-width and clears inline width
- **Decision:** collapsed panels set `min-width: 0` with `width: 0`, and JS clears the inline width
  (stashing it for restore) rather than out-specifying it.
- **Why:** a leftover `min-width: 200px` left an empty column; inline widths from drag/restore
  outrank any stylesheet class.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-28 entry

### 2026-08-27 — disabled is a user-input rule, not a selection rule
- **Decision:** wherever a select is repopulated or restored from saved settings, explicitly select
  the first non-disabled option.
- **Why:** `disabled` does not stop `select.value = x` nor the browser resting on index 0, and saved
  settings outlive the sources they name (gone tiles or keys).
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-08-27 entry

### 2026-08-26 — v2, a second implementation of the render pipeline [superseded]
- **Decision:** build a from-scratch Svelte 5 client + thin server (`v2/`, port 9100) reusing
  geo2stl/numpy2stl, to compare. Defining ideas: an opaque DEM handle instead of the MD5 cache-key
  handshake, and one typed settings object instead of 464 DOM ids.
- **Why:** it found v1 defects (base thickness inert — 31 mm for 40 asked; sea-level cap inverted).
- **Supersedes / superseded by:** superseded by [Standardise on Vue](#2026-09-26--standardise-on-vue-and-retire-v2)
- **Source:** decisions.md 2026-08-26 entry

### 2026-08-26 — UI pass left three design calls open
- **Decision:** implemented DEM sources from `GET /api/terrain/sources`, persistent export errors,
  export poll cap + cancel, auto-save on with dirty indicator, one workflow vocabulary, GZip, lazy
  region markers. Left open: Vue commit-or-drop, tiering the 306 controls, dead
  `DemSourceSection.vue`.
- **Why:** the half-adopted Vue middle (464 ids, 712 `getElementById`, 258 globals) is the
  expensive state; that call belonged to the user.
- **Note:** `dist/` is gitignored and served as fallback — `.vue` edits need `npm run build`.
- **Supersedes / superseded by:** Vue call answered by [Standardise on Vue](#2026-09-26--standardise-on-vue-and-retire-v2)
- **Source:** decisions.md 2026-08-26 entry

### 2026-10-29 — Photo solve and Plate align share code with the standalone tools
- **Decision:** the Plate align page and `tools/align_tool` both import save, load, refine, refetch
  and score from `city2stl/registration/align_edit.py` (new `api_score`). The Photo solve page
  loads `tools/photo_label/server.py` with importlib (`core/registration/photo_solve.py::tool`) and calls its
  `api_*` functions on a per-region `Config` built with `api_key=""`.
- **Why:** one implementation, two front ends; a fix lands in both. A Config with no key cannot send
  a Google request even if a route is added by mistake; jobs also run in `google_usage.cache_only()`.
- **Rejected:** copying the tool's code into `core/` — it would drift; proxying the tool's HTTP
  server — a second process and port for the same functions.
- **Supersedes / superseded by:** —

### 2026-10-29 — Heights read from a photo are kept in a sidecar with source "photo"
- **Decision:** Use these heights writes `<annotations>/<region>_photo_heights.json`
  (`{source: "photo", photos: {<photo>: {saved, heights: [{building, lat, lon, height_m, osm_height_m}]}}}`).
  It never edits OSM tags, survey or LiDAR heights. Phase 5 reads it as `height_source = photo_*`.
- **Why:** a camera fit from a few hand pairs is weaker than a survey; keeping it apart lets the
  height priority decide, and lets the user delete it.
- **Rejected:** writing into the region's building file — mixes provenance.
- **Supersedes / superseded by:** —

### 2026-10-29 — Plate align: Score and Refine use the saved pack rasters; env override for saves
- **Decision:** `score` and `refine` read the pack's saved `.npy` rasters, so they are disabled
  after a fresh fetch until it is saved. `ALIGN_GROUND_TRUTH_DIR` redirects saved placements
  (scratch runs and tests); `align_paths.ground_truth_dir()` reads it fresh.
- **Why:** the rasters on disk are what the registration code was validated against; tests and
  scratch servers must not write into the tracked `ground_truth/` folder.
- **Supersedes / superseded by:** —

### 2026-12-05 — Print view colours like Cura
- **Decision:** layers are coloured by line type with Cura 5.12's SimulationView colours (cura-light
  `theme.json`: inset_0 #e60000, inset_x #00e600, skin #e6e600, infill #e67300, support #00e6e6,
  support interface #3f7fff, skirt #00e6e6, prime tower #00ffff, travel #0000ff), with a "Colour by"
  menu (speed, line width, layer height, flow) on a blue-green-yellow-red ramp over the 2nd-98th
  percentile. The parser keeps speed and width per segment; the viewer rewrites only the colour
  attribute, and hidden line types are left out of a shared index buffer (vertex colours cannot be transparent).
- **Why:** the old 5-group palette did not match what users see in Cura; support and skirt were
  both "other".
- **Note:** Cura's support alpha (127) is not applied; line width is derived from E, so it is exact
  only for a 1.75 mm filament (`parseGcode` option `filamentMm`).
- **Source:** F-VIEWMODES phase C, `gcode-view.js`, `model-viewer.js::setGcodeColorBy`


### 2026-12-06 — Extrude side panel shows the cards for the current view
- **Decision:** `ModelContainer.vue` computes `panelMode = hasMesh ? viewMode : 'model'` and shows
  Model: Printed size, Size, Layers (city only), More, Download; Pieces: Printed size, Pieces,
  Download; Print: new Print card (printer, piece, profile, Slice) and Result card (time, filament,
  layers, Open in Cura, G-code). The existing cards are hidden with `v-show`, never `v-if`, because
  the plain modules under `js/modules/` read their control ids from the DOM at any time. Only the
  layer bar (bottom centre) and the colour/legend/travel card (top right) float over the 3D view.
- **Why:** user request 2026-12-06: "when we are in model mode certain things should show, when we
  are in print mode, other things should show".
- **Rejected:** `v-if` on the cards (breaks id lookups); keeping the Print controls as a floating overlay.
- **Source:** `ModelContainer.vue`, mockup `claude/mockups/2026-12-06-view-panels/`
