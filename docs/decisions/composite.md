# Composite DEM

How the composite heightmap is specified, computed (browser and server) and controlled. Layering
rationale: [composite-dem-design.md](../reference/composite-dem-design.md). Related:
[osm-water-hydrology.md](osm-water-hydrology.md) (rivers and lakes as composite sources),
[frontend.md](frontend.md).

### 2026-12-23 — The preview and export composites share one lakes build
- **Decision:** the `lakes` provider memoises its grid per box, options and base DEM bytes, one
  build per key at a time (`geo2stl/water_layers.py::make_lakes_source`, last
  `LAKES_MEMO_MAX` = 4 in memory). An empty answer (no water mask, Overpass down) is not kept.
  Both composites per settings change still run; their keys still differ. Outputs unchanged bit
  for bit, so `COMPOSITE_CACHE_VERSION` stays 11.
- **Why:** each settings change sends two composites at once over the same base: the 2D carve
  preview (`composite-dem.js::_hydroBody`, dem-merge on a weight-0 base: SRTMGL1, hydrorivers,
  lakes) and the final-height export (`final-height.js`, `buildCompositeLayerSpec`: the same plus
  `water_esa`). The difference is intended: the preview wants only the carve, the export lowers
  ESA water too. Base and river carve were already shared (memo and lock); the lakes were not.
  Colombia at 1100 px (click-through audit, 2026-12-23): lakes 1.2 s each alone, 2.1 s each side
  by side; the pair went from 2.9 s to 1.9 s wall (warm base and carve).
- **Rejected:** sending the same sources from both callers (the preview would wait on the ESA
  water layer and the export would lose it); serving the preview from the export's cached carve
  (they agree where finite, but the export runs only with final height on, and the remaining
  per-composite work is ~0.5 s); a disk cache for the lakes (a reopen already hits the composite
  cache).
- **Supersedes / superseded by:** —
- **Source:** perf audit `claude/e2e/perf/20261223-203826-server.log`

### 2026-10-14 — The DEM route uses the shared grid, and its cap is a cell budget
- **Decision:** `GET /api/terrain/dem` takes an OpenTopography grid from `shared_base_grid`
  (`geo2stl/dem.py::fetch_dem(shared_dim=dim)`) and reads ESA water at the shared grid's scale for
  every projection. The shared grid is capped at (2 x dim)² cells and 3 x dim on its longest side
  (`geo2stl/projections.py::shared_source_dim`) instead of 2 x dim on its longest side. Big boxes
  (>= 500,000 km²) start the carve worker pool before the reaches are read
  (`geo2stl/water_layers.py::start_carve_pool`). No cache version bumped: a carve for a given key
  is unchanged bit for bit; Norway's new shared shape is a new key.
- **Why:** the DEM route decoded the GeoTIFF per projection (Colorado 4-5.7 s, Norway 4.3 s per
  switch) and a finer per-projection ESA scale cost Norway an Earth Engine download (7 s).
  Norway's Mercator grid (596 x 1438, 0.86M cells) passed the old side cap, so three projections
  carved on their own (11-15 s). Norway cosine/equidistant pooled from the shared carve: 99.7 % of
  old river pixels within 1 px on the source grid (97.7 % after the categorical projection);
  Mercator identical.
- **Rejected:** a fast per-projection first answer with the shared carve in the background
  (option 3): not needed once the cold carve fit in ~8 s, and it doubles the work; raising the
  side factor to 2.5 (Norway-specific; a cell budget bounds any box).
- **Supersedes / superseded by:** amends the shared-grid entry below (its 2 x dim cap).
- **Source:** issues.md "Edit map: changing the projection changed nothing visible"; tests in
  `tests/test_geo2stl/test_shared_grid_carve.py`, `tests/test_geo2stl/test_water_mask_sea.py`.

### 2026-10-14 — The base DEM and the river carve are computed once per box on a shared grid, not per projection
- **Decision:** the composite and the rivers preview read a built-in base DEM once onto
  `geo2stl/projections.py::shared_source_shape` (the largest projection's source grid, capped at
  2 x dim; `geo2stl/dem.py::shared_base_grid`, memory LRU of 4, disk for OpenTopography, single
  flight). Rivers are carved once on that grid and each projection pools the per-order stack down
  to its own source grid by an exact partition max (`geo2stl/water_layers.py::pool_river_stack`;
  `pool_deepest` for the composite's relative grid). `COMPOSITE_CACHE_VERSION` 9, rivers preview
  print key v3; `RIVER_CARVE_VERSION` unchanged (a carve for a given key is unchanged).
- **Why:** the source grid depends on the projection, so each switch changed the carve key
  (shape and DEM hash) and re-ran everything. Europa at 600 px: composite 12.9 s and hydrology
  14.4 s per switch (river_carve 9.9 s, DEM GeoTIFF decode 3.6 s per request). Now a new
  projection with warm region caches: hydrology 0.14-0.26 s, composite 0.8-1.05 s. Against the
  old per-projection carve, 99.4-99.9 % of river pixels lie within 1 px (cosine, sinusoidal,
  none, lambert); Mercator, whose grid is the shared grid, is identical. The exact IoU is
  0.40-0.55 because channels sit one pixel apart, not because they are lost.
- **Rejected:** carve per projection with an LRU and single flight only (still ~10 s for each
  new projection); `resize_relative`'s ceil-window minimum filter for the pooling (a factor just
  above 1 becomes a 2-cell window and doubles river width); nearest resampling (drops 1-px
  rivers); reprojecting the river vectors per projection (still a snap and burn per projection,
  ~8 s).
- **Supersedes / superseded by:** —
- **Source:** issues.md "Edit map: changing the projection changed nothing visible"; tests in
  `tests/test_geo2stl/test_shared_grid_carve.py`.

### 2026-09-06 — Both engines keep compositing and the export falls back to the browser's values
- **Decision:** the browser keeps the live preview; the server composites at Apply and Export. An
  export uses the server spec only when every enabled channel has a server source; otherwise it
  ships the browser's computed values inline.
- **Why:** a server round trip per slider drag is far slower than the 80 ms client debounce. A
  partial server composite would export a mesh silently missing a layer the user enabled — worse
  than a slower, larger request.
- **Rejected:** remove one engine — the parity test is the mitigation, not deletion; send the spec
  anyway and build what the server can — silent loss.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-06 entry; [F-COMPOSITE3](../plans/active/F-COMPOSITE3-server-side-composite.md) Risks

### 2026-09-06 — Server composite pass-1 choices made during implementation
- **Decision:**
  - `MergeLayerSpec.weight` cap raised 10 to 100 (water folds `waterDepth * waterWeight` into one
    weight, which the panel pushes past 10 → would 422).
  - The base layer's weight is applied where the grid is built (default 1.0); it never reaches
    `blend_layers`, so the DEM weight was silently dropped.
  - Dict layer specs are coerced to `MergeLayerSpec` (export sends JSON dicts; processing reads by
    attribute).
  - `detail` joined the city-raster cache key (coarse and full requests collided).
- **Why:** each was a latent failure found wiring the panel to the server.
- **Supersedes / superseded by:** —
- **Source:** [F-COMPOSITE3](../plans/active/F-COMPOSITE3-server-side-composite.md) Pass 1 outcome; `app/server/schemas.py::MergeLayerSpec`

### 2026-09-06 — The server composite request is an ordered layer list
- **Decision:** the request is an ordered list of `MergeLayerSpec` (source, blend mode, weight,
  processing, `options` bag), not a flat mirror of the panel's ~25 parameters.
- **Why:** extends without a schema change (new channel = new registered source; reorder; same
  source twice). The panel maps losslessly: the browser's arithmetic is already
  `bScale*buildings - rCut*roads - rDepth*waterways + wScale*walls`, four independent terms = four
  layers. The only misfit, ESA's 11-class height table, is why `options` exists.
- **Rejected:** flat spec — cheaper now, but schema + client + server edits for every channel, and
  passes 2-3 add three more.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-06 entry; `app/server/routers/composite.py::compute_composite_dem`,
  `app/server/routers/composite.py::register_city_layer_sources`

### 2026-09-06 — An off switch and a zero weight are separate controls
- **Decision:** land cover, satellite vegetation and trails got an enable checkbox beside the
  weight, gated `enabled && weight > 0`, default true (output unchanged, no migration).
- **Why:** when zero doubles as off, switching off destroys the setting and it cannot be switched
  back on.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-06 entry

### 2026-09-06 — The layer engine owns stack state and the rack is a view
- **Decision:** `stacked-layers.js` owns order and active set (`getLayerOrder()`,
  `getActiveLayers()`, `layer-stack-changed` event); the rack in `LayerViewSection.vue` is a pure
  view. New per-layer properties go in its LAYERS table; class-specific extras in
  `LayerDisplaySections.vue`.
- **Why:** two racks disagreed about what a layer has; the hidden one existed because the module
  rendered UI instead of publishing state. A module that mutates shared state announces it; the UI
  never keeps a hand-maintained copy.
- **Rejected:** merging the two racks' markup — fixes the symptom, not ownership.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-06 entry

### 2026-09-05 — The Composite panel stays in application order
- **Decision:** Fetch and View list layers in `_layerOrder`; the Composite panel lists them in the
  order the arithmetic applies them, matching its pipeline caption.
- **Why:** consistency between a panel and what it controls beats consistency between panels.
- **Rejected:** make all four panels identical — the caption would describe something the panel no
  longer shows.
- **Supersedes / superseded by:** —
- **Source:** decisions.md 2026-09-05 entry

### 2026-07-19 — City data has two size tiers
- **Decision:** tier 1 (≤10 km diagonal) keeps full per-building detail; tier 2 (10-25 km) fetches
  roads, water and large buildings only (area threshold, no walls).
- **Why:** an 18.3 km SF region showed only tree height — client (10 km) and server (15 km) gates
  silently dropped all OSM data while land cover had no gate. User chose a coarse tier over lifting
  the cap.
- **Rejected:** one tier / raise the detailed cap — Overpass cost on dense cities.
- **Supersedes / superseded by:** —
- **Source:** [F-COMPOSITE2](../plans/done/F-COMPOSITE2-rebuild.md) Design decisions (AskUserQuestion)

### 2026-07-19 — Every contribution is a toggleable channel with its own histogram
- **Decision:** the base DEM became a toggle + weight channel; `cityWeight` split into independent
  buildings / roads / waterways / walls toggles + weights; histograms both per group and for the
  final composite; split view is a basic dual pane (composite | satellite) with synced pan/zoom.
- **Why:** user request — every layer should contribute its own channels; the split view avoided
  redesigning the stacked-layers architecture.
- **Rejected:** a full stacked-layers redesign for split view.
- **Supersedes / superseded by:** —
- **Source:** [F-COMPOSITE2](../plans/done/F-COMPOSITE2-rebuild.md) Design decisions
