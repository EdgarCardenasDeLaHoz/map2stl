# Frontend module map — map2stl

_Last updated: 2026-09-28_

Where each piece of browser code lives, and a one-line index of its functions.

- State, the Vue ↔ `window.appState` bridge, control ownership: [frontend.md](frontend.md)
- Stacked-layer canvases: [layer-system.md](layer-system.md)
- Architecture summary: [overview.md § Frontend](overview.md#frontend-summary)
- Paths are relative to `map2stl/`; `js/` below means `app/client/static/js/`.
- Citations are `file::symbol`. Find a definition with
  `grep -rn "function name\|name =" app/client/static/js/`.

---

## How the code is wired

- **Entry:** `app/client/static/js/main.js` imports every module for its side effects, then
  `app.js` last. `index.html` loads one script, vue-main.js (the Vite build of
  `app/client/static/js/vue/main-vue.ts`); it mounts Vue, then `import('../main.js')`, so
  there is one module graph and one copy of every module. Dev loop: every JS edit, `modules/**`
  included, needs `npm run build` (or the Vite dev server). See [frontend.md](frontend.md).
- **Modules call each other through ES imports** (`import { loadDEM } from '../dem/dem-main.js'`),
  not `window.*`; shared state is `window.appState`, events are `events` / `EV` from
  `modules/core/events.js`. What is still on `window`, and why: [frontend.md](frontend.md#wiring-imports-not-window).
  Where a table below still says `window.X`, read it as an export of that module.
- **Pure helper modules use real ES exports** (no DOM, no `window`), unit-tested under
  `tests/js/`. They are imported by other modules and by Vue components:

| Pure module | Imported by |
|---|---|
| `app/client/static/js/modules/export/print-scale.js` | `dem-main.js`, `export-handlers.js`, `viewer/pieces.js`, `viewer/overlays.js`, `viewer/gcode.js`, Vue |
| `app/client/static/js/modules/export/puzzle-cuts.js` | `viewer/pieces.js` |
| `app/client/static/js/modules/export/city-quickview.js` | `viewer/city.js` |
| `app/client/static/js/modules/export/city-fullmodel.js` | `viewer/city.js`, `viewer/colors.js`, `viewer/pieces.js` |
| `app/client/static/js/modules/export/colorbar-utils.js` | Vue (`views/model/useViewerStyle.ts` colour bar) |
| `app/client/static/js/modules/export/pieces-utils.js` | `viewer/pieces.js`, `export-handlers.js`, Vue (`views/model/usePieces.ts`) |
| `app/client/static/js/modules/export/gcode-view.js` | `viewer/gcode.js` (colours), Vue (`views/model/useSlice.ts` Print view: parse, time and filament text) |
| `app/client/static/js/modules/export/top-range.js` | `viewer/colors.js` (height colours over the top surface, floor excluded) |
| `app/client/static/js/modules/export/export-poll.js` | `export-handlers.js` |
| `app/client/static/js/modules/layers/composite-spec.js` | `composite-dem.js`, `export-handlers.js` |
| `app/client/static/js/modules/layers/hydrology-print.js` | `composite-dem.js`, `water-hydrology-combined.js`, Vue (`layerGroups.ts`, `EditLayersPanel.vue`) |
| `app/client/static/js/modules/layers/view-rotation.js` | `stacked-layers.js`, `city-overlay.js`, `city-render.js`, `river-lines.js`, Vue (`ViewRotateControl.vue`) |
| `app/client/static/js/modules/layers/river-style.js` | `water-hydrology-combined.js`, `river-lines.js` |
| `app/client/static/js/modules/layers/city-fetch.js` | `city-overlay.js`, `export-handlers.js`, Vue |
| `app/client/static/js/modules/layers/building-heights.js` | `export-handlers.js`, Vue |
| `app/client/static/js/modules/layers/landmark-overrides.js` | `export-handlers.js`, Vue |
| `app/client/static/js/modules/ui/guide-links.js` | `guides.js`, Vue |
| `app/client/static/js/modules/dem/dem-sampling.js` | Vue (`DemSamplingInfo.vue`) |
| `app/client/static/js/vue/lib/map/landmarks.ts` | Vue (`LandmarkSearch.vue`, `EdgeLandmarkWarnings.vue`) |

```mermaid
flowchart LR
    CORE["core/<br/>state, events, api"] --> DEM["dem/<br/>loader, main"]
    CORE --> LAYERS["layers/<br/>stack, composite, city, water"]
    CORE --> MAP["map/<br/>globe, bbox"]
    DEM --> EXPORT["export/<br/>viewer package, handlers"]
    LAYERS --> UI["ui/<br/>views, presets, curves"]
    MAP --> REGIONS["regions/"]
    UI --> EVENTS["events/<br/>wiring"]
    EVENTS --> APP["app.js"]
    VUE["vue/ (Pinia)"] -. "ids + appState bridge" .-> CORE
```

---

## `modules/` by folder

### `core/` — foundation

| File | Key symbols | Purpose |
|---|---|---|
| `storage-migrate.js` | `migrateStorageKeys` | Imported first: copies `strm2stl_*` localStorage keys to `map2stl_*` |
| `state.js` | `window.appState` | Pre-Vue Proxy store (`get/set/on/off/emit`); replaced by the Pinia bridge at DOMContentLoaded ([frontend.md](frontend.md#how-state-flows-windowappstate--pinia)) |
| `events.js` | `window.events`, `window.EV` | Event bus + constants. `EV.BBOX_CHANGED` fires from `setBboxRectangle`, the mini-map drag and a drawn rectangle; `EV.VIEW_CHANGED` from the end of `switchView` |
| `app-accessors.js` | `getMap`, `setMap`, `getBoundingBox`, `setSelectedRegion`, ... (get/set pairs) | Thin get/set over `window.appState` keys (map, layers, globe, sidebar state, water opacity) |
| `vue-bridge.js` | `registerLoadCoordinates`/`loadCoordinates`, `registerCityBuildingsPanel` + panel wrappers, `registerSidebar`, `registerGlobe`, `registerMapControls`, `registerCityLayerSetter`/`setCityLayer`, `registerClearLandmarkSearch`, `registerEditLayerWanted`, `markBridgeReady` | What Vue components hand to legacy modules when they mount; wrappers are no-ops until registered (F-GLOBALS step 13) |
| `test-hooks.js` | (assigns the e2e names) | The one module that writes test-facing names on `window`; see [frontend.md](frontend.md#wiring-imports-not-window) |
| `api.js` | `window.api` | All fetch helpers: regions, terrain, export, cities (`start/status/result/cancel`, landmarks), composite (`demMerge`, city raster), registration, mesh, geocode, cache (`clearRegion` only), settings (`default` only) |
| `ui-helpers.js` | `showToast`, `toastAnimation`, `toastDropIndex`, `toastLane`, `setLayerStatus`, `getProjectionParams`, `layerResolution`, `emitStackUpdate`, `decode*Values` | Toasts (plain text, max 3, errors persist until closed and stay closed, centred between the side panels; see frontend.md "Feedback surfaces"), layer status; `layerResolution(id)` is the grid a layer is fetched at (its own control, never below `#paramDim`, max 2000); `getProjectionParams()` is the single source of projection settings for every layer fetch (F-PROJ-DIMS); `emitStackUpdate` coalesces to one stack redraw per animation frame; base64 grid decoders |
| `job-stream.js` | `watchJob(id, {onStatus, fallbackPoll})` | Follows a background job over `GET /api/jobs/{id}/events`; `onStatus(body)` per event, the stream closes after the first non-`running` status; `fallbackPoll()` runs once when `EventSource` is missing or the stream fails before its first event or closes for good. Returns `close()`. Used by `MainHeader`, the Benchmark / Heights / Photo / Plate pages, `useSlice.ts`, `export-handlers.js::_pollTask` (a quiet stream gets one status fetch per 10 s for the stall watch), `viewer/city.js::_runFullModel`, `city-fetch.js::runCityFetch` |
| `usage-log.js` | `window.usageLog` (`pause`, `resume`, `flush`, `session`) | Local usage log (F-USAGE): capture-phase clicks and committed changes, `EV.BBOX_CHANGED` / `REGION_SELECTED` / `DEM_LOADED`, wraps `window.fetch` (every `/api/` call's status and ms), `showToast`, errors; batches to `POST /api/usage` every 5 s. Secret-looking controls are redacted; `map2stl_usage_log` = `off` pauses |
| `cache.js` | `waterMaskCache` | In-memory water-mask cache, oldest-inserted evicted first; `findEsa` lends a cached response's ESA grid to `loadEsaLandCover` when "Sharpen edges" (`#esaRefine`) is off (F-SPEED #10) (the cache-status panel and its 5 s poll were removed 2026-09-30) |

### `dem/` — DEM rendering

| File | Key symbols | Purpose |
|---|---|---|
| `dem-loader.js` | `mapElevationToColor`, `renderSatelliteCanvas`, `drawColorbar`, `drawHistogram`, `updateAxesOverlay`, `enableZoomAndPan` | Colormaps, colourbar, histogram, axes, DEM canvas zoom |
| `dem-stats.js` | `finiteRange`, `binCounts` | Pure one-pass range and histogram bins over the DEM values (used by `dem-main.js::_applyDemResult` and `drawHistogram`; it was filter + reduce + forEach over 1M values); tests `tests/js/demStats.test.js` |
| `dem-gridlines.js` | `drawGridlinesOverlay`, `recolorDEM`, `rescaleDEM`, `resetRescale` | Lat/lon gridlines; recolour / rescale the rendered DEM |
| `graticule.js` | `projectedFrac`, `geoAtFrac`, `conicAzimuthalModel`, `lccParameters`, `projectedAspect`, `projectedShape`, `graticuleLines`, `niceDegreeStep`, `formatDegree`, `bendsMeridians`, `frameAspect` | Pure: where a lat/lon lands in the projected height map (mirrors `geo2stl/projections.py`) and its inverse (`geoAtFrac`); the raster shape the server will return for a projection (`projectedShape`, mirrors `projected_shape`); the true grid's lines and labels; the shape the Edit map shows the height map at (`frameAspect`: the projected raster's own aspect, cosine bbox without a projection) |
| `grid-options.js` | `readGridSettings`, `explicitStepDeg`, `capStep`, `autoDegreeStep`, `normalizeSpacingMode`, `opacityFraction`, `withAlpha`, `parsePixelSpacing`, `parseCount`, `kmToDegLat`, `kmToDegLon`, `GRID_DEFAULTS`, `GRID_PRESET_FIELDS` | Pure: the Canvas grid controls read as one object (colour, opacity 0-100, spacing mode auto / km / degrees for the straight and true grids, DEM-pixel spacing for the pixel grid) and the km-to-degree arithmetic; shared by `drawLayerGrid`, `drawGridlinesOverlay` and `presets.js`. Test: `tests/js/gridOptions.test.js` |
| `projection-default.js` | `LARGE_PROJECTION_REGION_KM`, `defaultProjectionFor`, `applyDefaultProjection` | Projection a region without saved settings starts on: `laea` when its longest ground side is at least 1000 km, else `cosine`; `applyDefaultProjection` sets `#paramProjection` (and fires `change`) only while it is still on a default, called from `vue/composables/useRegionSelection.ts::selectCoordinate`; tests `tests/js/projectionDefault.test.js` |
| `projection-switch.js` | `afterPaint`, `awaitNewestDemLoad` | Pure timing helpers for `_switchProjection` (`events/event-listeners-map.js`): resolve once the queued frame has painted (rAF then one task, 50 ms fallback for a hidden tab), and wait for the switch's DEM load or whichever `loadDEM` replaced it (`window.loadDEM._controller` / `_promise`, set by `dem-main.js`), returning `landed`, `stale` (a newer pick) or `failed` (failed or cancelled); tests `tests/js/projectionSwitch.test.js` |
| `projection-preview.js` | `warpPixels`, `startProjectionPreview`, `markPreviewDemLanded`, `releaseProjectionPreview`, `settleProjectionPreview`, `endProjectionPreview`, `settlePreviewLayer`, `layerHasLanded`, `layerSettled`, `settleLayer`, `releaseSettles`, `previewCanEnd`, `unsettledModes`, `previewSize`, `isProjectionPreviewActive`, `projectionPreviewSource`, `projectionPreviewFrame`, `projectionPreviewTiming`, `projTiming`, `projTimingStart` | Instant preview when the projection changes: snapshots each loaded layer at most 600 px (`previewSize`), warps it into the new projection (pure `warpPixels`, row-affine nearest sample; a per-pixel inverse for `laea` / `lcc`, whose rows are not affine in latitude) and serves it as that layer's source until that layer has settled for the current pick (the DEM: landed and painted by the render worker, `canvas.dataset.pending` cleared; others: their own reload finished, with a picture, empty, cached or failed, via `settlePreviewLayer(mode, pick)`; a stale pick is ignored). The reload releases the preview rather than ending it, so layers that reload on their own (Rivers & lakes, Borders, Trails) keep their preview until they settle or 30 s pass (layers nothing reloads, e.g. the composite, are never settled by the release: they keep their preview until a new canvas appears). The end check runs at the release, at each `settlePreviewLayer`, at the DEM worker's paint (`dem/dem-main.js::_onDemWorkerMessage`) and on each stack redraw: the redraw alone (a requestAnimationFrame) never runs in a hidden pane, which held the pill 30 s whenever a layer settled after the release. The 30 s timeout logs the modes still unsettled (`unsettledModes`). When it ends, the module hides the `#projectionPreviewStatus` pill. Driven by the `#paramProjection` handler in `events/event-listeners-map.js` (`_switchProjection`), which reads the loaded frame (`_loadedFrame`) before `loadDEM` clears it, sends the DEM request, warps and paints the preview (`projection-switch.js::afterPaint`), then sends the other layer requests (Borders, Rivers & lakes, Trails, composite merge, water mask, land cover). A newer `loadDEM` that aborts the switch's DEM is waited for (`projection-switch.js::awaitNewestDemLoad`), not taken for a failure. `window.DEBUG_PROJ_TIMING = true` logs `[proj-timing]` request/landed times; tests `tests/js/projectionPreview.test.js` |
| `dem-main.js` | `loadDEM`, `renderDEMCanvas`, `populateDemSources`, `loadSatelliteImage`, `loadSatelliteRGBImage`, `WORKFLOW_STEPS` | DEM fetch + orchestration; renders pixels off-thread in `app/client/static/js/workers/dem-render-worker.js` |
| `dem-sampling.js` | `describeDemSampling`, `UPSAMPLE_WARN` | Pure: "~30 m → 165×165 real samples, upsampled to 600×600", warns above 4× |

### `layers/` — layer data, stack, composite

| File | Key symbols | Purpose |
|---|---|---|
| `stacked-layers.js` | `updateStackedLayers`, `setStackMode`, `setLayerVisible`, `moveLayer`, `setLayerOrder`, `setLayerOpacity`, `getLayerOpacities`, `getLayerStackState`, `applyLayerStackState`, `getLayerOrder`, `getActiveLayers`, `getHiddenLayers`, `applyStackedTransform`, `setSplitViewEnabled`, `clearAllLayerBuffers`, `drawLayerGrid`, `LAYER_CANVAS_IDS`, `LAYER_AUTOLOAD`, `LAYER_SOURCES`, `window.getLayerSourceCanvases` | The multi-layer stack; owns order and active set. See [layer-system.md](layer-system.md) |
| `layer-stack-state.js` | `DEFAULT_LAYER_ORDER`, `DEFAULT_LAYER_OPACITY`, `COMPANIONS`, `stackToRailOrder`, `railOrderToStack`, `moveRow`, `parseLayerState`, `serializeLayerState` | Pure: stack order (bottom first) vs the Layers rail order (top first), companion layers, the saved `view.layers` shape |
| `composite-dem.js` | `computeCompositeDem`, `applyCompositeToDem`, `previewComposite`, `buildCompositeLayerSpec`, `setupCompositeDemControls`, `window.prefetchCompositeHydro` | Additive, toggleable height channels + histograms. `prefetchCompositeHydro({bbox, grid})` starts the rivers/lakes dem-merge before the DEM lands (projection switch); the recompute reuses that fetch. OSM channels are 2D preview only; Apply/export use the terrain-only composite (F-ARCH). The only composite UI (the old merge panel and dem-merge.js were removed) |
| `composite-spec.js` | `FEATURE_SOURCES`, `WATER_TERRAIN_SOURCES`, `RIVER_SOURCES`, `waterTerrainLayers`, `buildCompositeLayerSpec`, `anyFeatureChannelEnabled`, `compositeInputKey`, `compositeApplyCheck` | Pure: panel params → server `MergeLayerSpec` list; Apply-to-DEM staleness guard |
| `mesh-layer.js` | `uploadMeshLayer`, `selectLibraryMeshFile`, `computeMeshHeightmap`, `autoRegisterMesh`, `suggestedMeshResolutionM`, `applyMeshRegistration`, `applyMeshToDem`, `clearMeshLayer` | STL/OBJ import (F-MESHIMPORT) → heightmap → registered `MeshImport` layer → optional DEM merge; `regions.js::selectCoordinate` clears it on region switch |
| `mesh-registration.js` | `openMeshRegistrationModal`, `closeMeshRegistrationModal`, `computeMeshRegistration`, `undoLastMeshPointPair`, `clearMeshPointPairs` | Point-pair picker (DEM vs mesh) feeding the `/register` affine fit |
| `water-mask.js` | `loadWaterMask`, `loadEsaLandCover`, `renderWaterMask`, `renderEsaLandCover`, `renderCombinedView` | Water mask + ESA land cover |
| `hydrology-print.js` | `riverSourceFromHydro`, `readHydrologyRiverControls`, `loadedDemGrid`, `nextDemGrid`, `hydrologyPrintQuery`, `readRiverDepthScale`, `readRiverDepthMm`, `readVectorRivers`, `readVectorRiversMinDepthMm`, `NEED_DEM_MESSAGE`, `LARGE_RIVER_REGION_KM`, `isLargeRiverRegion`, `riverLoadingMessage` | Pure: the one river-settings source (Fetch → Hydrology) and the print-model `/api/terrain/hydrology` query; `nextDemGrid` is the grid the next DEM fetch will use (form dim and source), so a reload can start before the DEM lands |
| `water-hydrology-combined.js` | `loadWaterHydrology`, `clearWaterHydrology`, `renderWaterHydrologyCombined`, `rerenderWaterHydrology` | Water + hydrology as one layer. Preview = print: the hydrology half asks for the composite's own river carve on the loaded DEM (`dem_source`, the DEM request's `dim`, Composite Depth ×); without a loaded DEM it shows "Load the DEM first" and requests nothing, unless given `loadWaterHydrology({grid})` (the projection switch passes `nextDemGrid()` so it fetches in parallel with the DEM). Legend tooltips count px (`order_counts_unit: "px"`) or reaches; sets `appState.waterHydrologyCanvas` and `appState.lastWaterHydrology`. Samples each canvas pixel from the grid (no forward copy, which striped narrower grids). `#hydroColorMode`: depth (blue) or Strahler order (`HYDRO_ORDER_COLORS`, legend `#hydroOrderLegend`), redrawn without a request. Skips the separate water mask when the hydrology grid carries `water_surface` |
| `trails-overlay.js` | `loadTrails`, `renderTrails`, `refreshTrailsCategories`, `clearTrails`, `cancelTrailsLoad` | Ski + hiking grids from `/api/terrain/trails`; retains `appState.lastTrailsData` so display controls repaint without refetching |
| `river-style.js` | `RIVER_RGB`, `RIVER_EDGE_RGB`, `RIVER_EDGE_ALPHA`, `HYDRO_ORDER_COLORS`, `orderColor`, `riverPixelColor`, `riverEdgeMask`, `riverLineWidthPx`, `rgb` | Pure: how rivers look on the Edit map (light cyan with a dark edge; Size colouring by Strahler order), for the carve layer and the river lines |
| `river-lines.js` | `window.drawRiverLines`, `window.riverLinesCSSDelta`; pure `decodeRiverLines`, `projectLines`, `visibleFrac`, `fracInside`, `fracToBbox`, `riverLinesQuery`, `strokeRiverLines` | River lines over the Edit map (`#hydroShowLines`, view only): `/api/terrain/river-lines` for the visible part of the region plus 25 %, refetched when the view leaves it or the zoom changes ×1.6; drawn screen-space on `#riverLinesCanvas` like the grid (stacked-layers.js `applyStackedTransform` / `_applyTransformCSS` call it); status key `layerStatus.riverLines` |
| `view-rotation.js` | `window.setViewRotation`, `resetViewRotation`, `applyViewRotation`, `restoreViewRotation`; pure `normalizeAngle`, `snapAngle`, `fitScale`, `rotationCss`, `unrotateClientPoint`, `angleFromPointer`, `ROTATE_SNAP_DEG`; DOM `stackLayoutRect`, `stackPoint`, `currentRotation` | Display-only rotation of the Edit map (CSS `rotate() scale()` on `#layersStack`, angle in `appState.viewRotation` + localStorage). Pointer code uses `stackPoint`, sizing code `stackLayoutRect`; control is `vue/components/dem/ViewRotateControl.vue` |
| `borders-overlay.js` | `loadBorders`, `renderBorders`, `clearBorders` | Border grid from `/api/terrain/borders` (view only); `loadBorders({activate, bbox, dim})` can fetch before the DEM lands (dim defaults to the DEM request's); keeps the grid so the Countries / States switches and colours repaint without refetching |
| `final-height.js` | `decodeFloat32`, `refreshFinalHeight`, `renderFinalHeight`, `finalHeightSubtitle` | Edit layer "Final height" (stack key `FinalHeight`, view only): POSTs `export-handlers.js::cityExportBody()` to `/api/export/terrain-height` when the layer is on and the body changes (1.5 s debounce, stale request aborted), draws the float32 mm grid min-max scaled through `buildColorLUT(#finalHeightColormap)` into `appState.finalHeightSourceCanvas`; `finalHeightSubtitle` gives the rail row's "min–max mm" / "computing…". Shows terrain, water, rivers and trees; no buildings or roads |
| `city-overlay.js` | `loadCityData`, `cancelCityFetch`, `clearCityOverlay`, `selectCityBuilding`, `enhanceBuildingHeights`, `_drawCityCanvas` | OSM fetch (via `city-fetch.js`), terrain Z, feature pre-bake, building picking |
| `city-render.js` | `renderCityOverlay`, `renderCityOnDEM`, `_renderViaWorker`, `loadCityRaster` | City overlay painting (off-thread in `app/client/static/js/workers/city-worker.js` when OffscreenCanvas is available; each view keeps its last picture) + `/api/cities/raster` layer |
| `city-fetch.js` | `runCityFetch`, `summarizeCityFetch`, `mirrorHost`, `LAYER_STATE_ICON`, `cityPanelOsmParams`, `cityBuildOsmParams` | Pure: start → poll → result of the background city fetch; per-layer summary for `CityFetchProgress.vue` |
| `building-heights.js` | `summarizeBuildingHeights`, `heightSourceGroup`, `buildingsWithOverrides`, `hasOverrides` | Pure: height-source summary, histogram; City Model `layer_data` with overrides |
| `landmark-overrides.js` | `overridesForBuild`, `draftFromSpec`, `specFromDraft`, `overrideLabel`, `validHeight`, `MAX_HEIGHT_M`, `meshBounds`, `CATEGORY_LABELS` | Pure: landmark override specs (osm / ndsm / mesh / height), F-LANDMARK |

### `map/` — map, globe, bbox

_F-VUEMIGRATE slice (2026-12-31): `bbox-panel`, `compare-view`, `new-region`, `landmarks`, `bed-preference` left `modules/map/`; their new homes are below._

| File | Key symbols | Purpose |
|---|---|---|
| `map-globe.js` | `initMap`, `initGlobe`, `setTileLayer`, `toggleDemOverlay`, `toggleTerrainOverlay`, `toggleMapGrid` | Leaflet map + Three.js globe; raster overlays go through Mercator ([why](../decisions/frontend.md#2026-08-30--raster-overlays-are-resampled-to-mercator-before-they-touch-the-map)) |
| `vue/composables/useBboxEditor.ts` (panel: `vue/components/views/BboxPanel.vue`) | `setBboxRectangle`, `setBboxInputValues`, `reloadFromInputs`, `saveBboxToRegion`, `useBboxMiniMap`, `syncBboxMiniMap`, `useGridRedraw` | Bbox bar + mini-map. `setBboxRectangle` is the one writer of `appState.boundingBox`; `setBboxInputValues` is display only ([why](../decisions/frontend.md#2026-08-28--one-helper-owns-appstateboundingbox)) |
| `vue/composables/useCompareView.ts` (`vue/components/views/CompareView.vue`) | `updateCompareCanvases` | Inline side-by-side layer compare in the Edit view |
| `vue/lib/map/landmarks.ts` | `toBbox`, `bboxKey`, `extendBboxToInclude`, `bboxContains`, `placeCaption` | Pure helpers for `LandmarkSearch.vue` and `EdgeLandmarkWarnings.vue` |
| `vue/lib/map/bed-preference.ts` | `readBedPreference`, `bedAspect`, `BED_KEY` | The bed chosen in Extrude, shaping the new-region suggestion box |
| `vue/composables/useNewRegionDraw.ts` | `newRegion` (`suggest`, `startDraw`, `fromSuggestion`, `onCreated`, `cancel`, `save`, `requestSave`, `sizeText`), `useNewRegionDraw` | New-region flow on the Explore map; announces `map2stl:new-region` (phase, box, `drawing`) for `NewRegionCard.vue` and `RegionList.vue` |
| `vue/lib/map/bbox-fields.ts` | `bboxFields`, `bboxNumbers`, `setBboxFields` | Reactive N/S/E/W field state bound by `BboxPanel.vue` |

### `regions/` (all moved into `vue/`; the folder is gone)

| File | Key symbols | Purpose |
|---|---|---|
| `vue/composables/useRegionSelection.ts` | `selectCoordinate`, `goToEdit` | Region selection (clears layer caches, loads settings, fits the map, fires `EV.REGION_SELECTED`) and "select then open Edit"; called by `vue/stores/regions.ts` and the legacy modules |
| `vue/lib/regions/region-links.ts` | `openRegionFromLocation`, `parseRegionHash`, `regionHash`, `findRegionIndex` | Shortcut links `#region=<name>&tab=explore\|globe\|edit\|extrude`: opens the named region on start-up and on `hashchange`; keeps the address bar in step on `EV.REGION_SELECTED` and `EV.VIEW_CHANGED` (`history.replaceState`) |
| `vue/lib/regions/printed-models.ts` | (report loaded by `vue/stores/regions.ts::loadPrinted`: fetch `/api/regions/printed`, poll 3 s while scanning, sets `appState.printedModels`) `printedEntry`, `printedPrimary`, `printedTitle`, `printedDiff`, `hasDiff`, `printedDiffTitle`, `regionAspect`, `formatSizeMm` | "Printed" flag: pure lookup, tooltip and "differs from the printed file" helpers (longest side > 2 %, footprint aspect > 3 %); shared by `vue/explore/RegionList.vue` and `MainHeader.vue` |
| `vue/explore/regionList.ts` | `REGION_CATEGORIES`, `regionTags`, `regionMatchesCategory`, `categoryMenu`, `matchesSearch`, `continentPool`, `buildListModel`, `groupByContinent`, `resolveContinent` | Pure (replaces `region-ui.js`): list model for the Explore sidebar (viewport set or all, paged 20, continent groups) and the category filter (all / ski / printed / untagged) with live counts |
| `vue/explore/RegionList.vue`, `RegionEditor.vue`, `regionBoxes.ts` | `#coordCategoryFilter` select, Ski / City / Printed pills; tag-chip editor writing `tags` / `tags_auto` / `tags_removed`; `startRegionBoxes` | Vue Explore sidebar list, region editor (replaces `SidebarListView` / `SidebarEditView` / `region-editor.js`) and saved-region boxes on the Leaflet map (replaces `region-boxes.js`); category state in `vue/stores/regions.ts` (`setCategory`, `isPrinted`, `categories`) |
| `vue/lib/regions/viewport-regions.ts` | `selectViewportRegions`, `VIEWPORT_REGION_LIMIT` | Pure: regions that intersect and fit the view, largest first, ≤ 20, plus the selected one |
| `vue/lib/regions/region-geometry.ts` | `bboxSizeKm`, `formatBboxSize`, `formatBboxDims`, `boxAround`, `placeBox`, `parseBbox`, `regionBoxStyle`, `regionHaloStyle`, `REGION_ACCENT` | Pure: box size in km ("12.4 × 8.1 km · 100 km²"), N/S/E/W parsing, Leaflet box styles |
| `vue/lib/regions/continent.ts` | `detectContinent` | Pure: continent of a lat/lon for sidebar grouping. Coarse polylines: Mediterranean coast (southern Spain, Sicily, Malta, Crete are Europe), Suez / Red Sea (Sinai, Levant, Arabia are Asia), Bosphorus (Istanbul's historic centre is Europe), Caucasus crest, Urals at 60 E |
| `vue/composables/useRegionImportExport.ts` | `useRegionImportExport` → `exportRegionsJson`, `importRegionsJsonFile` | Bulk JSON export/import |

### `export/`

| File | Key symbols | Purpose |
|---|---|---|
| `city-fullmodel.js` | `parseModelParts`, `toViewerFrame`, `partColor`, `staleParts`, `satelliteUVs`, `splitFacesBySlope`, `takesSatelliteImage`, `sameBuildKey`, `previewRequestBody` | Pure: the finished City Model's parts file (`/api/export/model-parts/{task_id}`) mapped into the viewer's frame; planar satellite UVs, the 60 deg steep-face split and the part-to-image mapping |
| `city-detail.js` | `cityDetailFields`, `roofShapesValue`, `bboxIntersects`, `coversTrees`, `surveyCoverage`, `surveyCoverageReady`, `fetchSurveySources`, `clearSurveyCoverage`, `ALHAMBRA_BBOX`, `TREE_PROVIDERS` | F-DETAIL request fields (`roof_shapes`, `reference_landmarks`, `layers.trees`), the Alhambra extent test, and the per-box survey-coverage cache (GET `/api/cities/survey-sources`) |
| `city-quickview.js` | `buildingPrisms`, `groundRange` (min/max terrain under a footprint: corners, edges, interior), `WALL_SINK_MM`, `demGroundMm`, `roofKind`, `roofHeightM`, `MIN_HEIGHT_MM`, `ROOF_HEIGHT_SHARE`, `ROOF_MAX_SHARE`, `MIN_ROOF_MM`, `withoutOpenEnclosures`, `isLowDefaultFootprint` | Pure: building footprints as prisms on the 3D preview by the City Model's height rule (quick view until the City Model build); open castle / fort enclosures left out, as the City Model prints them as a wall ring (`city_model.is_open_enclosure`); gabled / hipped roofs from `roof:shape` + `roof:height` (hip needs a convex outline; internal `_pitchedRoof`, `_isConvex`) |
| `model-viewer.js` | `initModelViewer`, `previewModelIn3D`, `haversineDiagKm`, `updatePuzzlePreview`, `puzzleEdgesFor`, `resetPuzzleEdges`, `clearViewerModel`, `resetViewerCamera`, `setViewerNormals`, `setViewerWireframe`, `setViewerSatRoofs`, `setViewerAutoRotate`, `refreshCityLayers`, `updateBedOutline`, `rebuildViewerColors`, `viewerColorbar`, `showPieces`, `setPiecesMode`, `setPieceVisible`, `setPiecesExplode`, `isolatePiece`, `selectPiece`, `clearPieces` (Pieces view: one mesh per split piece, `pieces-selected` event on click), `showGcode`, `setGcodeLayer`, `setGcodeTravel`, `setGcodeColorBy`, `setGcodeTypeVisible`, `gcodeLegend`, `setGcodeMode`, `clearGcode` (Print view: sliced layers as line segments, one buffer with a draw range per layer over a shared index, last layer bright and the rest dimmed; Cura-style colouring by line type or a speed / width / layer height / flow ramp, recoloured in place without re-parsing, hidden line types dropped from the index; `_recolorGcode`, `_rebuildGcodeIndex`, `_gcodeHiddenIds`) (ramp stops and the displayed mesh's z range in mm; `viewer-colors-changed` window event after each recolour or mesh build) (`_recolor`, `_emitColorsChanged`, `_applySatelliteTexture`, `_paintFullParts`, `_swapMaterial`, `_dropPartsTexture`, `_paintWater`, `_updateCityQuickView`, `_scheduleFullModel`, `_runFullModel`, `_cancelFullModel`, `_cancelFullTask`, `_showCityFull`, `_fallBackToQuickView`, `_applyViewMode`, `_realMaterial`, `_visibleBounds`, `_fitCamera`, `_orbitBy`, `_wheelZoom`, `_cursorHit`, `_interacting`, `_setPixelRatio`, `_renderHud`, `_elevColor`, `_heightColors`) | Three.js preview of the server's mesh; puzzle cuts draped on the terrain (`_topSurfaceGrid`, `_surfaceMm`), hidden unless `appState.cutView` shows them and draggable only in its `edit` setting; HUD (mesh stats, ground-grid cell size, printer bed) instead of labels over the model; layer solids flat-shaded and the colormap muted; colormap or satellite drape (texture from the Edit tab's satellite canvas, fetched at ≥ the DEM's resolution, UVs from each vertex's DEM pixel); on the finished model one shared texture drapes terrain, roads, railways, trails and green (and buildings with the roofs switch), faces steeper than 60 deg get plain soil colour via material groups |
| `gcode-view.js` | `parseGcode`, `typeId`, `formatPrintTime`, `formatFilament`, `layerText`, `TYPE_NAMES`, `TYPE_COLORS`, `TYPE_LABELS`, `TRAVEL_COLOR`, `COLOR_MODES`, `segmentValues`, `percentileRange`, `rampColor`, `rampCss`, `lineWidth`, `flowMm3s`, `legendText` | Pure Cura-flavour G-code parser for the Print view: layers with extrude / travel segments, a type, speed (F) and line width (from E, 1.75 mm filament) per segment and a layer height (merged when collinear or shorter than 0.2 mm; G92 E and M83 handled), the Cura 5 line-type palette, the blue-green-yellow-red ramp with a 2nd-98th percentile range for the numeric Colour by modes, plus the time, filament and layer texts |
| `export-handlers.js` | `downloadSTL`, `runSplitForView`, `cancelSplitForView`, `splitBodyKey`, `splitTask` (Pieces view: the download's job, kept for reuse; `pieces-progress` / `pieces-loaded` / `pieces-failed` events), `downloadModel`, `downloadCrossSection`, `downloadFitTest`, `exportPuzzle`, `exportCityModel`, `runPreflight`, `cancelExport`, `_demSettings`, `_asyncExport` | Exports, puzzle and City Model builds, pre-flight |
| `export-poll.js` | `EXPORT_STALL_TIMEOUT_MS`, `createStallWatch`, `formatElapsed`, `exportProgressText` | Pure: stall-based give-up, progress text |
| `puzzle-cuts.js` | `evenEdges`, `nearestEdge`, `moveEdge`, `minPieceMm`, `gridKey`, `isCustom`, `roundEdges`, `tonguePath`, `knobFits`, `knobSize`, `legacyMargin`, `legacyHalfWidth`, `LEGACY_MARGIN_MM`, `LEGACY_DEPTH_MM`, `MIN_AUTO_PIECE_MM`, `cutPolyline`, `jigsawCuts` | Pure: puzzle cut positions (mm from west / south) and the jigsaw outline the server cuts |
| `cut-state.js` | `normalizeCuts`, `activeCut`, `cutsWith*` (Active/Added/Renamed/Box/without), `nextCutName`, `clampBox`, `resizeBox`, `moveBox`, `cropDemToCut` (DEM grid cropped like server `crop_grid`), `featuresInBox`, `cutPrintMm`, `cutReadout`, `cutScaleNote`, `cutFilename`, `sidecarName`, `decodeRecipeHeader`, `mergeRecipeCuts`, `getCuts`, `setCuts` (stores `appState.cuts`, autosaves, re-runs preview + Final height), `withCut` (adds `cut`, `region_name`, optionally `region_settings`) | F-CUT: the region's named cuts and the request fields every export carries |
| `cut-map.js` | `createCutMap` | F-CUT: the Cut card's Leaflet mini map (region outline, draggable cut, draw mode) |
| `recipe-import.js` | `uploadRecipe`, `planImport`, `summaryRows`, `uniqueName`, `openRecipe` | F-CUT: "Recreate from export…" (POST `/api/recipes/import`, select or create the region, apply settings and cut) |
| `print-scale.js` | `modelScale`, `bboxDiagonalKm`, `bboxLongestSideKm`, `formatGroundLength`, `parseBedSize`, `DEFAULT_BED`, `defaultPieceMm`, `piecesNeeded`, `fillBedMmPerPx`, `bedFitMm` | Pure: model scale, bed size, piece grid (ports of `city_model.choose_scale` / `puzzle.plan_grid`) |

### `ui/`

| File | Key symbols | Purpose |
|---|---|---|
| `view-management.js` | `switchView`, `switchDemSubtab`, `setupDemSubtabs`, `saveCurrentRegion`, `deleteRegion`, `renderSidebarTable`, `toggleBboxLayerVisibility`, `toggleDemSettingsPanel`, `_setSidebarViews`, `loadSelectedRegionDem` | Tabs and sub-tabs (`switchView` is null-safe for any view name); sidebar list/table view (the mode itself is `SidebarPanel.vue`'s); region delete (confirm → `DELETE /api/regions/{name}` → reload); show/hide region boxes on the map; "Load DEM ›" on the Explore map (clicks `#tabEdit` then `#loadDemBtn`) |
| `app-setup.js` | `setupStackedLayers`, `loadAllLayers`, `setupAutoReload` | Init wiring; `loadAllLayers` uses `Promise.allSettled` |
| `presets.js` | `initPresetProfiles`, `applyPreset`, `collectAllSettings`, `applyAllSettings`, `saveNewPreset`, `revertPreset`, `loadSelectedPreset`, `setupAutoSave`, `_migratePreset`, `loadAndApplyRegionSettings`, `flushPendingAutoSave` | Presets, auto-save, `PRESET_VERSION` migration, revert snapshot. Region settings are a whole-JSON PUT, so: a stale settings GET (another region selected meanwhile) applies nothing and returns null; a failed GET blocks autosave for that region until a load succeeds; `flushPendingAutoSave` (called by `regions.js::selectCoordinate`) saves a debounced edit under the region being left; PUTs go out in order on one chain. `city.building_scale` is the "Building height" slider (`#cityLayer_buildings_value`, default 1); a saved 0.5 loads as 1 (`_legacyBuildingScale`). Sends `projection.clip_valid_region` only; `city.trails_layer` `{enabled, mode, value}` (Off / Raised / Cut in and the amount) is restored through `vue-bridge.js::setCityLayer` (registered by `CityLayersCard.vue`) |
| `curve-editor-state.js` | `CurveEditorState`, `CURVE_PRESETS` | Curve editor state class + presets |
| `curve-editor.js` | `initCurveEditor`, `applyCurveTodem`, `undoCurve`, `redoCurve`, `setCurvePreset`, `drawCurve` | Elevation curve editor |
| `keyboard-shortcuts.js` | `setupKeyboardShortcuts` | Ctrl+1/2/3 = Explore / Edit / Extrude (the header tabs; no Globe shortcut), Ctrl+S, Ctrl+R, Ctrl+Z/Y, Escape, arrows, G |
| `guide-links.js` | `parseGuideLocation`, `guideHref`, `guideLinkTarget` | Pure: `/guides#slug/anchor` links |

### `events/` — listener wiring

| File | Key symbols |
|---|---|
| `event-listeners.js` | `setupEventListeners` (entry, called from `app.js`) |
| `event-listeners-map.js` | `_setupMapAndDemListeners`, `_setupBboxListeners` |
| `event-listeners-export.js` | `_setupModelExportListeners`, `_setupCityAndExportListeners` |
| `event-listeners-ui.js` | `_setupResizablePanel`, `_setupSettingsJsonToggle` |

### `workers/`

| File | Started by | Purpose |
|---|---|---|
| `app/client/static/js/workers/dem-render-worker.js` | `app/client/static/js/modules/dem/dem-main.js::_getDemWorker` | Elevation + colour LUT → RGBA pixels |
| `app/client/static/js/workers/city-worker.js` | `app/client/static/js/modules/layers/city-render.js::_getCityWorker` | City layers onto an OffscreenCanvas → ImageBitmap |

---

## Vue components

Under `app/client/static/js/vue/components/`. Store and bridge: [frontend.md](frontend.md#vue-layer).

| Folder | Components (parent) |
|---|---|
| `layout/` | `AppShell` (App), `MainHeader` ("?" menu; also the Region tags modal: `startDetectSki`, `pollDetectSki`, `showSkiInExplore`), `MeshRegistrationModal` (AppShell) |
| `shared/` | `CollapsibleSection` |
| `dem/` (F-DESIGN, F-EDITPANEL) | `EditLayersPanel` (DemContainer), `LayerSettings` + `settings/SetRow` (DemSettingsPanel) |
| `sidebar/` | `SidebarPanel` (App); `RegionListTable` (SidebarPanel); list and editor now in `vue/explore/` (`RegionList`, `RegionEditor`) |
| `views/` | `ContentArea` (App); `MapContainer`, `DemContainer`, `ModelContainer` (ContentArea); `LandmarkSearch`, `EdgeLandmarkWarnings` (MapContainer, DemSettingsPanel); `PreflightPanel`, `ModelScorePanel`, `CutCard`, `RecipeImport` (ModelContainer, via the `views/model/` cards) |
| `views/` (Tools) | `BenchmarkPage` (ContentArea; shown when `activeView === 'benchmark'`, opened from the `MainHeader` Tools menu; formatting helpers `modules/ui/benchmark-format.js`) |
| `dem/` | `DemSettingsPanel`, `CityBuildingsPanel` (DemContainer); in DemSettingsPanel: `PresetsSection`, `ProjectionSection`, `FetchLayersSection`, `CityLandmarksSection`, `VisualizationSection`, `LayerViewSection`, `LayerDisplaySections`, `CompositeDemSection`, `MeshImportSection`, `PlateRegistrationSection`; in FetchLayersSection: `CityFetchProgress`, `DemSamplingInfo` |
| `shared/` | `CollapsibleSection` (used throughout) |

- **Layers rail (Edit, left):** `EditLayersPanel.vue` owns visibility (an eye on every row but
  Canvas: `toggleEye` -> `setPreviewVisible`, map only; Terrain's eye hides it in 2D only), the model
  (a switch on Rivers, Buildings, Satellite, Trails only: `toggleModel` -> `setInModel`; putting a
  layer in also shows it, nothing else couples them; `EditLayer.viewOnly` rows have the eye alone),
  opacity (selected row) and order (drag or
  Alt+Up/Down; top of the list is drawn on top). Saved per region as `view.layers`.
  `#layersHideBtn` (◀ Hide) folds it to the `#layersCollapsedTab` (▶ Layers) tab, remembered per
  browser (`localStorage` `map2stl_editLayersCollapsed`). `#layersCompactBtn` (◀◀) narrows it to a
  56 px icons-only rail (thumbnail, dim when off the map, corner dot green when in the print, name and
  status as the title; `map2stl_editLayersCompact`). The water row's dot is busy and says
  `riverLoadingMessage` while `layerStatus.waterHydrology` or `riverCarve` (composite-dem.js
  `_fetchHydro`) is `loading`.
- **Layer rack:** `LayerViewSection.vue` is a view over `stacked-layers.js` and rebuilds on the
  `layer-stack-changed` window event.
  [why](../decisions/composite.md#2026-09-06--the-layer-engine-owns-stack-state-and-the-rack-is-a-view)
- **Plate registration / model scoring** (F-REGION §5, F-LANDMARK §6):
  - `PlateRegistrationSection.vue` (Composite tab): pick a library plate → `api.registration.match`
    → `start` → poll `status` → verdict + placement; **Save to sidecar** posts through
    `api.mesh.setLibraryLocation`.
  - `ModelScorePanel.vue` (Export tab, City Model): scores `osmCityData.buildings` (with
    `cityHeightOverrides`) or an uploaded STL against `api.registration.criticReferences`.
  - `MeshImportSection.vue` auto-register shows the `scores` breakdown and a `report_url` link.
- **Landmarks panel** (F-LANDMARK §3–§5): `CityLandmarksSection.vue` → `api.cities.landmarks`,
  `landmarkPreview`; saves via `api.regions.saveLandmark` + `appState.cityLandmarkOverrides`.

---

## `main.js` import order

Foundation before dependents; keep it:

```
core/storage-migrate → core/events → core/api → core/storage/cache → core/ui-helpers → core/usage-log → core/state
dem/dem-loader → dem/dem-gridlines → ui/presets → ui/curve-editor-state → ui/curve-editor
layers/city-overlay → layers/city-render → layers/stacked-layers → layers/composite-dem
layers/mesh-layer → layers/mesh-registration
export/export-handlers → export/model-viewer → map/compare-view
vue/composables/useRegionSelection → layers/water-mask
layers/water-hydrology-combined → layers/trails-overlay
map/map-globe → regions/regions → map/bbox-panel
ui/app-setup → ui/keyboard-shortcuts
events/event-listeners-map → events/event-listeners-export → events/event-listeners-ui → events/event-listeners
ui/view-management → dem/dem-main → app.js
```

Pure modules (`composite-spec`, `city-fetch`, `print-scale`, ...) load through the imports above.

---

## Standalone pages

Not part of `main.js`; each owns its page.

| Script | Page | Purpose |
|---|---|---|
| `app/client/static/js/reports.js` | `app/client/templates/reports.html` (`GET /reports`) | Pipeline results browser: `/api/reports/index`, `/api/reports/registration` |
| `app/client/static/js/guides.js` | `app/client/templates/guides.html` (`GET /guides`) | In-app SOP guides from `/api/guides/{slug}`; imports `guide-links.js` |

## Notes

- Vendor globals: `window.L` (`/static/vendor/leaflet.js`, `leaflet-draw.js`), `window.THREE`
  (cdnjs r128) load before the module scripts.
- Colormap names in the UI must match the branches in
  `app/client/static/js/modules/dem/dem-loader.js::mapElevationToColor`.

## Preset lifecycle

```mermaid
flowchart LR
    DEFS["loadServerDefaults()<br/>GET /api/settings/default"] --> DV["appState.defaults<br/>read by _dv()"]
    DV -.-> APPLY
    INIT2["initPresetProfiles()"] --> LOAD["Load from localStorage"]
    LOAD --> MIG["_migratePreset(preset)<br/>fill from built-in defaults<br/>_version: PRESET_VERSION"]
    MIG --> READY["Presets ready"]
    READY --> SELECT["loadSelectedPreset()"]
    SELECT --> SNAP["_presetSnapshot = collectAllSettings()"]
    SNAP --> APPLY["applyAllSettings(preset)"]
    APPLY --> REVERT{"User reverts?"}
    REVERT -->|Yes| RESTORE["revertPreset(): applyAllSettings(_presetSnapshot)"]
    REVERT -->|No| SAVE["saveNewPreset()"]
    SAVE --> LS["localStorage ← {settings, _version}"]
```

---

## Function index

One line per function. `window.*` unless marked (private) or (export).

### `app.js`

| Function | Purpose |
|---|---|
| `clearLayerCache()` | Reset DEM, water mask, layer bboxes/status, composite and satellite canvases |
| `clearLayerDisplays()` | Clear layer canvases + status indicators |
| `getCurrentBboxObject()` | `{north, south, east, west}` from the bbox or the form |
| `isLayerCurrent(layer)` | True if the layer's bbox matches the current one |

### `dem-loader.js`, `dem-gridlines.js`

| Function | Purpose |
|---|---|
| `mapElevationToColor(t, cmap)` | 0–1 → RGB |
| `renderSatelliteCanvas(vals, w, h)` | RGB pixels → canvas |
| `updateAxesOverlay(N, S, E, W)` | Axis labels |
| `drawColorbar(min, max, cmap)` | Colourbar legend |
| `drawHistogram(values)` | Elevation histogram + cumulative |
| `enableZoomAndPan(canvas)` | Wheel/drag zoom on the DEM canvas |
| `drawGridlinesOverlay()` | Height-map overlay: straight grid (colour, opacity, auto/km/degrees spacing) and pixel grid; positions through `graticule.js::projectedFrac`; settings from `grid-options.js::readGridSettings` |
| `recolorDEM()` | Re-render the DEM with current settings |
| `rescaleDEM(vmin, vmax)` / `resetRescale()` | Rescale display / back to data range |

### `dem-main.js`

| Function | Purpose |
|---|---|
| `loadDEM(highRes?)` | Fetch, render, update state; snapshots `appState.lastDemRequest`. A new call aborts the previous one; `window.loadDEM._controller` and `_promise` hold the newest call's AbortController and promise (read by `projection-switch.js::awaitNewestDemLoad`) |
| `renderDEMCanvas(vals, w, h, cmap, vmin, vmax)` | Elevation LUT → canvas (via the worker) |
| `populateDemSources()` | Fill `#paramDemSource` from `GET /api/terrain/sources` |
| `loadSatelliteImage()` | ESA land cover (classification raster) |
| `loadSatelliteRGBImage({dim?})` | ESRI satellite imagery (`dim` overrides the resolution control; the 3D drape asks for ≥ the DEM grid) |
| `updatePrintDimensions()` | Print-size readout |

### `water-mask.js`, `water-hydrology-combined.js`

| Function | Purpose |
|---|---|
| `loadWaterMask()` | `/api/terrain/water-mask` (cached) |
| `loadEsaLandCover()` | ESA land cover |
| `renderWaterMask(data)` / `renderEsaLandCover(data)` | Render to canvas |
| `renderCombinedView()` | DEM + water + land cover |
| `loadWaterHydrology()` | Water mask + print-model hydrology (`hydrologyPrintQuery`: `dem_source`, `dim`, `source`, `min_order`, `width_scale`, `depth_scale`, projection) in parallel → combined canvas |
| `clearWaterHydrology()` | Clear combined canvas + `appState.waterHydrologyCanvas` |

### `trails-overlay.js`

| Function | Purpose |
|---|---|
| `loadTrails({activate})` | Fetch `/api/terrain/trails`, retain payload, render. `activate` (default true) switches the layer on; `loadAllLayers` and `LAYER_AUTOLOAD` pass false |
| `renderTrails(data?)` | Paint ski + hiking; ski wins on overlap; area masks tinted; optional colour-by-difficulty (palette by region: green/blue/black in North America and Australia/NZ, green/blue/red/black elsewhere; `trails-overlay.js::trailsDifficultyPalette()` gives the legend its palette); fires `trails-rendered` |
| `_viewSettings()` (private) | Read every Trails Display control in one place |
| `refreshTrailsCategories()` | Repaint from the retained payload; never refetches |
| `clearTrails()` / `cancelTrailsLoad()` | Clear / abort |

### `city-overlay.js`, `city-render.js`

| Function | Purpose |
|---|---|
| `loadCityData()` | `POST /api/cities/start` + poll (`city-fetch.js`), terrain Z, store `osmCityData` |
| `cancelCityFetch()` | Abort and cancel the server task |
| `clearCityOverlay()` | Remove city overlays |
| `selectCityBuilding(...)` | Pick a building on the overlay |
| `_drawCityCanvas(ctx, ...)` | Core draw: buildings in height buckets, coloured by height (thin black outline, 32 footprints per path, `pxScale` arg for the hi-res DEM overlay), sub-pixel skipped |
| `_buildingPalette()` | One colour per height bucket from `#cityColormap` ("Colour buildings by"; `inherit` = DEM colormap); `null` for `single` (one colour, opacity by height) |
| `isBuildingPart(props)` | True for an OSM `building:part` (mirrors city2stl `is_part`); the map draws parts after outlines (both `_drawCityCanvas` and `city-worker.js`), so a tall outline never hides its own parts |
| `_buildingHeightRange(fc)` | 2nd-98th percentile of `height_m`, the span the building colours cover; cached on the FeatureCollection |
| `_observeDemCanvasSize(canvas)` (city-render.js) | ResizeObserver re-rendering the DEM overlay when its displayed size changes |
| `renderCityOverlay()` | Paint the overlay on the stack (worker when available) |
| `renderCityOnDEM()` | Paint `.city-dem-overlay` on the DEM image |
| `loadCityRaster()` | `/api/cities/raster` (sends `appState.osmCityTaskId`, falls back to the features on error) → `appState.cityRasterSourceCanvas` |

### `stacked-layers.js`

| Function | Purpose |
|---|---|
| `updateStackedLayers()` | Draw each active layer into its buffer, then composite onto `#stackViewCanvas` in `_layerOrder`. Each layer's source canvas comes from `LAYER_SOURCES` through `projection-preview.js::projectionPreviewSource` (the warped preview while a projection change loads). A layer with no source gets its buffer emptied, not kept: a kept buffer is composited at the old pixel density |
| `window.getLayerSourceCanvases()` | The real source canvas of each active layer (what the projection preview snapshots) |
| `setStackMode(mode)` | Toggle a layer; switching on fetches missing data via `LAYER_AUTOLOAD` ([why](../decisions/frontend.md#2026-08-28--layers-fetch-their-own-data-when-switched-on)) |
| `moveLayer(mode, delta)` | Swap past the next active layer; fires `layer-stack-changed` |
| `setLayerVisible(mode, on, opts)` | Show/hide a layer without touching the model flags (the rail's eyes); `opts.user` remembers a hide |
| `getHiddenLayers()` | Copy of the layers hidden by the eye or saved hidden; the terrain's "show what prints" pass skips them |
| `setLayerOrder(order)` | Replace the draw order (bottom first); fires `layer-stack-changed` |
| `setLayerOpacity(mode, v)` / `getLayerOpacities()` | Per-layer alpha |
| `getLayerStackState()` / `applyLayerStackState(saved)` | The saved `view.layers` (order, opacity, visibility) out / in; parse rules in `layer-stack-state.js::parseLayerState` |
| `getLayerOrder()` / `getActiveLayers()` | Copies of the order and the active set (read by `LayerViewSection.vue`) |
| `setSplitViewEnabled(on)` / `isSplitViewEnabled()` | Composite / Satellite side-by-side |
| `applyStackedTransform()` | Shared CSS zoom/pan transform |
| `enableStackedZoomPan()` | Wheel/drag + hover tooltip on `#layersStack` |
| `drawLayerGrid()` | Edit map grids on `#layerGridCanvas`, mapped onto `appState.demLayout`: pixel (`#showPixelGrid`), straight (`#showGridlines`) and true (`#showRealGrid`, inner `drawTrueGrid`, via `graticule.js::graticuleLines`). All default on; colour, opacity and spacing (auto / km / degrees; pixel grid in DEM px, default 100) come from `grid-options.js::readGridSettings`, persisted by `presets.js` under `GRID_PRESET_FIELDS`. `grid-options.js::syncGridSpacingRows` shows the spacing inputs that apply |
| `clearAllLayerBuffers()` | Free every buffer and reset zoom (region change) |

### `composite-dem.js`, `composite-spec.js`

| Function | Purpose |
|---|---|
| `computeCompositeDem()` | Terrain channels (DEM, water, land cover, satellite, trails; kept for Apply) then city channels for the 2D preview only |
| `_hydroContribution(w, h)` (private) | Rivers + lakes for the preview: posts the `waterTerrainLayers` stack on a zero-weight DEM to `/api/composite/dem-merge`, so only the server's carve returns |
| `_trailsContribution(w, h)` (private) | Retained trails relief resampled to the DEM grid; deeper cut wins; weight defaults to 0 |
| `applyCompositeToDem()` | Refuse stale / flat results (`compositeApplyCheck`), copy the terrain-only composite into `lastDemData.values`, publish `appState.compositeLayerSpec` |
| `buildCompositeLayerSpec({includeFeatures})` | Wrapper over the pure builder; terrain-only unless `includeFeatures` |
| `setupCompositeDemControls()` | Wire sliders, toggles, buttons, split view; `change` on `#hydroSource` / `#hydroMinOrder` / `#hydroWidthFactor` re-carves when rivers are on |
| `_syncRiverParamsFromHydrology()` (private) | Copy river source / min order / width from Fetch → Hydrology into `params`; called by `_currentInputs`, `_hydroContribution`, `buildCompositeLayerSpec`, `_updateContribStatus` |
| `_drawHistogram(canvas, values)` / `_renderAllHistograms(channels)` (private) | Per-channel + combined histograms |
| `FEATURE_SOURCES` (export) | `osm_buildings/roads/waterways/walls`; preview only, filtered out of `composite_layers` at export |
| `buildCompositeLayerSpec(params, ctx, opts)` (export) | Panel params → ordered `MergeLayerSpec` list; `{layers, unsupported}` |
| `WATER_TERRAIN_SOURCES` / `RIVER_SOURCES` (export) | `hydrorivers`, `natural_earth_rivers`, `lakes` — terrain sources (`geo2stl/water_layers.py`) that stay in the export spec |
| `waterTerrainLayers(params, dim)` (export) | River + lake layers, shared by the spec and the preview |
| `compositeInputKey(...)` / `compositeApplyCheck(result, current)` (export) | Input identity; `{ok}` or `{ok:false, reason}` |

### `mesh-layer.js`, `mesh-registration.js`

| Function | Purpose |
|---|---|
| `uploadMeshLayer(file)` / `selectLibraryMeshFile(relPath, filename)` | Upload or pick from the mesh library |
| `computeMeshHeightmap(opts)` | Heightmap for the DEM bbox; preview canvas |
| `autoRegisterMesh(opts)` | Geocode filename → automatic OSM registration → always opens the manual picker |
| `suggestedMeshResolutionM(bbox)` | ~300 px on the longer side |
| `applyMeshRegistration(result)` | Render `MeshImport`; fires `mesh-import-registered` |
| `applyMeshToDem(blendWeight)` | Patch `lastDemData.values` inside the mesh footprint |
| `clearMeshLayer()` | Reset mesh state; called on region switch |
| `openMeshRegistrationModal()` / `computeMeshRegistration()` | Show picker / POST pairs to `/register` |
| `undoLastMeshPointPair()` / `clearMeshPointPairs()` | Edit pending pairs |

### `model-viewer.js` and `viewer/`

F-SPLITFILES: `model-viewer.js` is the entry (`clearViewerModel`, the F-DETAIL listener, auto-rebuild). The rest lives in `modules/export/viewer/`: `state.js` (`V`, the shared mutable fields, and the `_gcode` / `_pieces` / `_full` registries), `camera.js` (`initModelViewer`, orbit, zoom, fit), `overlays.js` (grid, axes, bed outline, HUD), `preview.js` (`previewModelIn3D`, `_readBuildParams`, `_createPreviewGate`, `_replaceMesh`), `city.js` (quick view, finished model, `haversineDiagKm`), `colors.js` (colours, layers legend, satellite, view modes), `pieces.js` (cut lines, Pieces view, cut drag), `gcode.js` (Print view). The table below lists the functions by name; find a name's file with `grep -n "function <name>" modules/export/viewer/`.

| Function | Purpose |
|---|---|
| `initModelViewer()` | Three.js scene |
| `previewModelIn3D()` | Build the preview; sets `appState.modelPreviewState` |
| `haversineDiagKm()` | Bbox diagonal |
| `updatePuzzlePreview()` | Draw the jigsaw cut outline at `appState.puzzleEdges` or evenly, on the terrain surface; nothing while `appState.cutView` is `hidden` |
| `puzzleEdgesFor(cols, rows)` | Dragged cuts `{col_edges_mm, row_edges_mm}`, null for even |
| `resetPuzzleEdges()` | Back to the even split |
| `clearViewerModel()` | Drop the mesh, overlays, HUD and background City Model build (region change); resets the preview gate |
| `resetViewerCamera()` | Fit the camera to everything shown (`_visibleBounds`: terrain, quick view, finished parts) |
| `setViewerWireframe(on)` / `setViewerNormals(on)` | View modes, applied to every displayed mesh and to new ones (`_applyViewMode`) |
| `_wheelZoom(e)` (private) | Wheel zoom: `exp(deltaY*0.0017)` (~18 %/notch), toward the terrain point under the cursor (`_cursorHit`, cached per wheel burst) when zooming in; min distance 2 % of the fitted distance, max 800 |
| `_interacting()` / `_setPixelRatio(r)` (private) | Drag/zoom draws at pixel ratio 1 (drawing buffer only), full ratio back after 150 ms idle |
| `setViewerAutoRotate(on)` | Orbits the camera (`_orbitBy`), so parts, cuts and bed outline stay aligned |
| `refreshCityLayers()` | City layer edit, or the #cityAlhambra / #cityRoofShapes / #cityTrees switches: quick view now, finished model rebuilt after a 1.5 s debounce |

### `export-handlers.js`

| Function | Purpose |
|---|---|
| `downloadSTL()` / `downloadModel(format)` / `downloadCrossSection()` | Exports |
| `downloadFitTest()` | Puzzle fit-test coupon STL (Puzzle details › Fit test) |
| `exportPuzzle()` / `exportCityModel()` | Async builds; bodies from `_puzzleExtra()` / `_cityExtra()` |
| `_asyncExport(format, extra, fileName)` (private) | Start → poll → download; stall-based give-up |
| `_demSettings()` (private) | DEM part of the body from `appState.lastDemRequest` (+ composite spec) |
| `runPreflight(format)` | `POST /api/export/preflight` with that build's body |
| `cancelExport()` | Stop polling (client-side) |

### `regions/`

| Function | Purpose |
|---|---|
| `loadCoordinates()` | Fetch regions, draw boxes + list (`drawRegionBoxes`) |
| `selectCoordinate(i)` | Select + fly to region |
| `goToEdit(i)` | Open region in Edit |
| `exportRegionsJson()` / `importRegionsJsonFile(file)` | Bulk JSON |

### `ui/`

| Function | Purpose |
|---|---|
| `initPresetProfiles()` / `applyPreset(p)` | Load presets / apply one |
| `collectAllSettings()` / `applyAllSettings(s)` | Settings object ↔ form |
| `initCurveEditor()` / `applyCurveTodem()` | Curve editor setup / apply |
| `undoCurve()` / `redoCurve()` | Curve history |
| `CurveEditorState.interpolate(x)` (method) | Spline value at x∈[0,1]; backs a 1024-entry LUT |
| `switchView(view)` / `switchDemSubtab(tab)` | Tabs; `switchView` skips a missing tab or container instead of throwing |
| `setupDemSubtabs()` | Idempotent sub-tab wiring; re-runs on each Edit entry ([why](../decisions/frontend.md#2026-09-04--a-setup-function-that-re-runs-must-bind-idempotently)) |
| `_setSidebarViews(state)` | List or table view for a sidebar mode |

### `map/`

| Function | Purpose |
|---|---|
| `initMap()` / `initGlobe()` | Leaflet map + draw control / Three.js globe |
| `setTileLayer(key)` | Switch base tiles |
| `toggleDemOverlay(show)` | Terrain overlay on the map |
| `updateCompareCanvases()` | Inline layer compare (Edit view); now `vue/composables/useCompareView.ts` |

### `guides.js` (standalone, ES module)

State is module-local (`state`); nothing is on `window`.

| Function | Purpose |
|---|---|
| `openGuide(slug, anchor, {push})` | Fetch `/api/guides/{slug}` when it changes, render + TOC, update URL, scroll |
| `fromLocation()` | URL → `{slug, anchor}` |
| `renderList()` / `renderToc(toc)` | Guide list; TOC |
| `trackSections(toc)` | IntersectionObserver TOC highlight |
| `wrapTables(root)` | Horizontal scroll at phone width |
| `openLightbox(img)` / `closeLightbox()` | Screenshot lightbox |

"? Guide" links live in `DemSettingsPanel.vue` and `ModelContainer.vue`; the Guides row is in
the header's "?" help menu (`MainHeader.vue`). Tests: `tests/js/guideLinks.test.js`.

### `reports.js` (standalone)

One IIFE on `window.reportsPage`.

| Function | Purpose |
|---|---|
| `load()` / `loadRegistration()` | Fetch the index + registration reports, rerender |
| `renderRegistration()` | Align-pack table + report list |
| `currentRegions()` / `currentRows()` | Apply search + quality filters |
| `renderTotals()` / `renderSidebar()` | Header chips; sidebar lists |
| `seedTable(rows, withRegion)` | Per-seed metrics |
| `renderOverview()` / `renderRegionOverview(pane)` | All regions / one region |
| `loadHeights(dir)` | `/api/reports/heights/{dir}` |
| `renderPanoramas()` / `renderViews()` | Panorama lanes / street-view grid |
| `renderActive()` / `setTab(tab)` | Draw the visible tab |
| `selectRegion(dir)` / `selectAll()` | Sidebar selection |
| `openFile(url, label)` / `openLightbox(src, cap)` | Report iframe / image overlay |
| `init()` | Wire tabs, filters, search, lightbox; `load()` |

### Photo-label tool page (`tools/photo_label/index.html` + `static/*.js`)

Plain ES modules, no build step: `index.html` is the markup, `static/main.js` boots it. This
section lists only the entry points; the module-by-module map is the "Page" bullet in
[docs/index/photo-label.md](../index/photo-label.md). Paths:
`tools/photo_label/static/<module>.js::<function>` — `layoutWide`, `drawMeasuredOutlines`, `loadBuildings` in `draw.js`;
`autoRegisterStrip` in `strip.js`; `heightText`, `fpTip` in `map2d.js`. Mode, tool switches and the Settings sheet:
`ui.js::setMode`, `setTool`, `setAutoScreen`, `applyUi`, `openSheet`; header Saved state and context pill: `chrome.js::setSaved`, `syncCtx`.

| Function | Does |
|---|---|
| `layoutWide()` | Wide-photo layout (aspect over `WIDE_ASPECT`, e.g. a pano strip): toggles the `widePhoto` body class and resizes the canvas |
| `autoRegisterStrip()` | Auto register on a pano strip: renders Google 3D at the seed's 12 frame poses, matches each against the strip, sends all pairs to the cylindrical solve |
| `heightText(p)` | Words for a footprint's or projected building's height and its source (`osm_tag`, `osm_levels`, `published`, `measured_withheld`, `default`) with the measured / published figures |
| `fpTip(p)` | Map tooltip text of a footprint: name plus `heightText` when the pipeline knew the height |
| `drawMeasuredOutlines(list)` | Dashed yellow outline at the measured height of `measured_withheld` buildings (the server's `measured_outline` rings) |
| `loadBuildings()` | `/api/project` for the solved camera, sends the `#hModeSel` "Heights: published / measured" choice; changing it reprojects |
