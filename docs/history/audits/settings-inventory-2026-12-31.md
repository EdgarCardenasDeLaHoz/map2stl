# UX review, phase 2: settings inventory, usage evidence and regrouping (2026-12-31)

Phase 2 (steps 7–9) of [F-UXREVIEW](../../plans/active/F-UXREVIEW-design-review-methods.md): every
setting in Extrude, Edit and the header dialogs, how often each was changed, and a regrouping by
the user's goal with PNG mockups for approval. Phase 1 findings (U1–U8) are in
[ux-heuristic-2026-12-31.md](ux-heuristic-2026-12-31.md).

## Summary

- **200 settings** (Extrude 72, Edit 108, Explore 12, header dialogs 8); 20 marked beginner-needed,
  34 maybe.
- **51 settings are not saved per region** and reset on reload; **7 client defaults differ** from
  `app/defaults.py::REGION_DEFAULTS` (base 5 vs 10 mm, fit height 20 vs 30, grid 3×3 vs 4×4, knob
  Auto vs 20/8 mm, colour map, outline tolerance, lay out on plates). Found by reading code;
  only the visible values (base 10 mm, 3×3) were confirmed in the running app.
- **Usage (one user, 261 sessions, 2026-09-30 to 12-24):** 66 sessions reached Extrude by tab, only
  9 did an explicit download, slice or fit test; 62 sessions sat in Extrude a median 14 min and left
  without a download. Base height, contours, engraving, cross-section and custom bed size were never
  changed.
- **Proposal:** Extrude panel = Printed size, Size on the bed, Height, (Layers), Download, then More
  (Pieces & joints, Detail & surface, Label & contours, 3D view, Tools). Four mockups in
  [ux-2026-12-31/mockups/](ux-2026-12-31/mockups/).

## Step 7: settings inventory

Sources: `tests/e2e/settings_inventory.json` (labels per screen), the components named below, and `app/defaults.py::REGION_DEFAULTS` (F-DEFAULTS).
Client paths are relative to `app/client/static/js/`.
"Saved" means `modules/ui/presets.js::collectAllSettings` writes it into the region settings; "not saved" means it lives in the DOM or a component ref and resets on reload.
Effect: **print** = changes the exported model; **fetch** = changes what is downloaded; **display** = screen only; **action** = a button.
The always-visible Extrude card labels are listed once (Size card, Download, More), not per screen.

### Extrude: Size card

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Cut (Whole region / + New cut / Cut name) | Size card, Cut row | Whole region | - | print (extent) | maybe | `cuts` | |
| Printer | Size card | 220x220 (Ender) | mm | print (bed limit, Fill bed) | Y | localStorage `map2stl_bed` (per browser) | Print view has its own fixed 220x220 printer |
| Max size / Longest side (mm) | Size card | mm/px x DEM size | mm | print (XY scale) | Y | `export.mm_per_pixel` (via `#mmPerPixel`) | Same field as More > Resolution |
| Fill bed | Size card | action | - | print (XY scale) | Y | `export.mm_per_pixel` | |
| Height | Size card | x1 (true scale), or 20 mm when Vertical = fit | x or mm | print (Z) | Y | `export.exaggeration` or `export.model_height` | Same fields as More > Exaggeration / Fit height |
| Base | Size card | 5 | mm | print | Y | `export.base_height` | **Mismatch:** server 10.0 |
| Reset (Size) | Size card | action | - | print | Y | - | Resets mm/px 1, height x1/20, base 5 |

### Extrude: Download

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| 3MF / STL / OBJ | Download | 3MF | - | print (file format) | Y | client only (ref) | |
| Download puzzle (.zip) / model + pieces (.zip) | Download | action | - | print | Y | - | Label differs for town regions |
| Recreate from export | Download | action | - | print (restores settings) | N | - | |

### Extrude: Check before printing

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Which build to check | Check before printing | City Model | - | action scope | N | client only (ref) | |
| Run pre-flight | Check before printing | action | - | display (report) | maybe | - | |

### Extrude: More > Vertical & surface

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Resolution | More > Vertical & surface | 1.0 | mm/px | print (XY scale) | N | `export.mm_per_pixel` | Same field as Size > Max size |
| Exaggeration | More > Vertical & surface | 1.0 | x | print (Z) | N | `export.exaggeration` | Same field as Size > Height; separate from Edit Terrain > Height (`dem.depth_scale`) |
| Fit height | More > Vertical & surface | 20 | mm | print (Z) | N | `export.model_height` | Same field as Size > Height. **Mismatch:** server 30.0; client's own fallback also 30 |
| Vertical | More > Vertical & surface | auto | - | print (Z mode) | N | sent as `z_mode`, **not saved** | Server key `export.z_mode` exists but presets.js never collects it |
| Smoothing | More > Vertical & surface | 3 | px (median) | print | N | sent as `median_size`, **not saved** | Server key `export.median_size` exists but is not collected |
| Sea-level cap (+ enable) | More > Vertical & surface | off | - | print | N | `export.sea_level_cap` | `export.floor_val` (0.0) has no visible control |
| Solid mesh | More > Vertical & surface | on | - | display (preview) | N | client only | |

### Extrude: More > Engraving & contours

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Engrave label (+ enable) | More > Engraving | off | - | print | maybe | `export.engrave_label` | |
| Label text | More > Engraving | "" (= region name) | - | print | maybe | `export.label_text` | |
| Contours (+ enable) | More > Engraving | off | - | print | N | `export.contours` | |
| Contour interval | More > Engraving | 100 | m | print | N | `export.contour_interval` | |
| Contour style | More > Engraving | engraved | - | print | N | `export.contour_style` | |

### Extrude: More > Cross-section

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Cut along | More > Cross-section | lat | - | print (section STL) | N | client only | |
| Cut at (+ Mid) | More > Cross-section | blank (Mid button) | deg | print (section STL) | N | client only | |
| Slab depth | More > Cross-section | 5 | mm | print (section STL) | N | client only | |
| Download cross-section STL | More > Cross-section | action | - | print | N | - | |

### Extrude: More > Model score

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Model | More > Model score | buildings | - | display (score) | N | client only | |
| Against | More > Model score | "" | - | display (score) | N | client only | |
| Score this model / refresh | More > Model score | action | - | display | N | - | |

### Extrude: More > 3D view

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Colours | More > 3D view | terrain | - | display | maybe | client only | Same ref as Edit Satellite > "Colour the 3D model" |
| Wireframe | More > 3D view | off | - | display | N | client only | |
| Normals | More > 3D view | off | - | display | N | client only | |
| Auto-rotate | More > 3D view | off | - | display | N | client only | |
| Reset view | More > 3D view | action | - | display | maybe | - | |

### Extrude: Pieces view

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Split into pieces | Pieces | off | - | print | Y | **not saved** (`#puzzleEnabled`) | |
| Columns (X) | Pieces > Grid | 3 | count | print | Y | `split.split_cols` | **Mismatch:** server 4 |
| Rows (Y) | Pieces > Grid | 3 | count | print | Y | `split.split_rows` | **Mismatch:** server 4 |
| City piece size | Pieces (town) | 200, then shorter bed side - 10 | mm | print | maybe | **not saved** | |
| Auto | Pieces > Grid | action | - | print (grid from bed) | Y | - | |
| Cut lines Hide / Show / Move | Pieces | Hide | - | display; Move edits print cuts | maybe | client only (`store.cutView`) | Move acts on the same grid as Columns/Rows |
| Lay out on plates | Pieces | checked in HTML; export falls back to false | - | print (3MF layout) | maybe | **not saved** | HTML default and code fallback disagree |

### Extrude: Pieces > Joints sub-page

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Knob shape | Joints | notched | - | print | N | `split.knob_shape` | |
| Tabs per edge | Joints | 2 | count | print | N | `split.tabs_per_edge` | **Not in REGION_DEFAULTS** |
| Knob width | Joints | blank = Auto | mm | print | N | `split.knob_width_mm` | **Mismatch:** server 20.0; presets.js fills a missing value with 20, not Auto |
| Knob depth | Joints | blank = Auto | mm | print | N | `split.knob_depth_mm` | **Mismatch:** server 8.0 (same fill issue) |
| Clearance | Joints | 0.45 | mm | print | maybe | `split.clearance_mm` | |
| Corner radius | Joints | 0.5 | mm | print | N | `split.corner_radius_mm` | |
| Bottom bevel | Joints | 0.4 | mm | print | N | `split.chamfer_mm` | Label vs key name differ (bevel / chamfer) |
| Engrave ids + north arrow | Joints | on | - | print | N | **not saved** (export body `engrave_ids`) | |
| Print a fit-test joint | Joints | action | - | print | maybe | - | |
| Reset dragged cuts | Joints | action | - | print | N | - | Acts on the Cut lines > Move edits |

### Extrude: Print view

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Printer | Print | fixed 220x220 | mm | display (constant `PRINT_BED`) | N | constant | Ignores the Size card printer choice |
| Piece to slice | Print | first piece | - | print (slice) | Y | client only | |
| Print profile | Print | first in list | - | print (slice) | maybe | localStorage `map2stl.printProfile` | Key uses `map2stl.` not `map2stl_` |
| Prepare print pieces / Slice | Print | action | - | print | Y | - | |

### Extrude: City layers card (town region)

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Street View heights | Size card (town) | auto | - | print (building heights) | N | sent as `panorama_heights`; not collected by presets.js | Server key `city.panorama_heights` = auto |
| Include single readings | Size card (town) | on | - | print | N | client only (`appState.panoHeights`) | |
| Layers Reset | Layers card | action | - | print | maybe | - | |
| Buildings: on / mode / amount | Layers > Buildings | on, Extrude, x1.0 | x height | print | Y | `city.building_scale` (on/off not saved) | Same input as Edit City > Composite > Building height; separate `compositeBuildingScale` (composite-dem.js:55) |
| Fortifications | Layers > Buildings | on, x1 | x height | print | N | **not saved** | |
| City walls | Layers > Buildings | on, x1 | x height | print | N | **not saved** | Edit City Composite "Walls" is the same; "Wall height on the map" is a separate value |
| Towers | Layers > Buildings | on, x1 | x height | print | N | **not saved** | |
| Churches | Layers > Buildings | on, x1 | x height | print | N | **not saved** | |
| Small buildings in regions over 10 km | Layers > Buildings | print | - | fetch (`coarse_buildings`) | N | client only | |
| Roads: on / mode / amount | Layers > Roads | on, raised, 0.4 | mm | print | maybe | **not saved** | Also Edit City Composite Roads; "Road cut on the map" 0.5 m and "3D city: road depth" 0.0 m are two more road depths |
| Rail: on / mode / amount | Layers > Rail | on, raised, 0.3 | mm | print | N | **not saved** | Also Edit City Composite Rail |
| Trails: on / mode / amount | Layers > Trails | off, raised 0.3 (cut-in 0.6) | mm | print | maybe | `city.trails_layer` | Same input as Edit Trails Composite "Raised by". **Not in REGION_DEFAULTS** |
| Parks / green: on / mode / amount | Layers > Parks | on, raised, 0.2 | mm | print | N | **not saved** | Also Edit City Composite Parks |
| Built-up area: mode / amount | Layers > Built-up | Auto, raised 0.5 | mm | print | N | `city.builtup_layer` | **Not in REGION_DEFAULTS** |
| Water: on / mode / amount | Layers > Water | on, cut, 1.0 | mm | print | maybe | on/off in `city.layers`; amount **not saved** | Also Edit City Composite Water; "Water cut on the map" 3 m and "3D city: water offset" -2.0 m are two more |

### Edit: Terrain

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Colours (Terrain / Viridis / Rainbow / Gray) | Terrain > View | rainbow | - | display | maybe | `view.colormap` | **Mismatch:** server `terrain`; presets.js:543 only applies a saved value, so unsaved regions stay rainbow. Legacy select also has jet/hot the buttons cannot show |
| Fit colours to the heights | Terrain > View | on | - | display | N | **not saved** | Also in the legacy Elev Range row |
| Lowest / Highest colour at | Terrain > View | empty | m | display | N | `view.rescale_min/max` | Also in the legacy Elev Range row |
| Composite colours | Terrain > View | Same as DEM | - | display | N | **not saved** | |
| Height curve (Linear / Peaks / Depths / S-Curve, Undo, Redo, Apply, Reset, Sea) | Terrain > View > Height curve | Linear | - | print (elevation remap) | N | `view.elevation_curve`, `elevation_curve_points`, `_vmin/_vmax` | Stored under `view.*` though it changes the print |
| Elevation source | Terrain > Fetch | server-resolved (`dem.dem_source`) | - | fetch | maybe | `dem.dem_source` | |
| Find landmarks / Tallest N | Terrain > Fetch > Landmarks | 10 | count | fetch | N | **not saved** (request only) | |
| Reload terrain | Terrain > Fetch | action | - | fetch | maybe | - | |
| Height | Terrain > Composite | 0.5 | x | print | maybe | `dem.depth_scale` | Same control as legacy "Depth" (different label and tooltip). A second Z multiplier beside Extrude Exaggeration |
| Lower the sea and lakes | Terrain > Composite | on | - | print | N | `dem.subtract_water` | |
| Water lowered by | Terrain > Composite | 0.05 | x height | print | N | `dem.water_scale` | |

### Edit: Canvas

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Straight grid | Canvas > View | on | - | display | N | `view.gridlines_show` | Same control as Grid & map options checkbox |
| True grid | Canvas > View | on | - | display | N | `view.real_grid_show` | Same as sub-page |
| Pixel grid | Canvas > View | on | - | display | N | `view.pixel_grid_show` | Same as sub-page |
| Compare with satellite | Canvas > View | action | - | display | maybe | - | |
| Straight grid opacity / colour | Canvas > View > Grid & map options | 20 / #ffffff | % | display | N | `view.gridlines_opacity/_color` | **Not in REGION_DEFAULTS** |
| Spacing (Auto / km / deg) | Grid & map options | auto | - | display | N | `view.gridlines_spacing_mode` (+ `gridlines_km`, `gridlines_custom`) | **Not in REGION_DEFAULTS** |
| Lines / Grid line density | Grid & map options | 10 | lines | display | N | `view.gridlines_count` | |
| True grid opacity / colour | Grid & map options | 100 / #ffd60a | % | display | N | `view.real_grid_opacity/_color/_mode` | **Not in REGION_DEFAULTS** |
| Pixel grid opacity / colour / Every | Grid & map options | 100 / #ff0000 / 100 | % / - / px | display | N | `view.pixel_grid_opacity/_color/_spacing` | **Not in REGION_DEFAULTS** |
| Layers / Compare (sub-page header) | Grid & map options | - | - | display | N | - | |
| Projection | Canvas > Fetch | cosine | - | fetch / print (shape) | N | `projection.projection` | |
| Detail | Canvas > Fetch | 600 (50-2000) | px | fetch / print (resolution) | maybe | `dem.dim` | |
| Reload all layers after a Detail change | Canvas > Fetch | on | - | fetch | N | **not saved** | |
| Saved presets (Load / Save / Delete) | Canvas > Fetch > Saved presets | none | - | all settings | N | localStorage `map2stl_userPresets` | |
| Trim empty edges | Canvas > Fetch | on | - | fetch / print | N | `projection.clip_valid_region` | |
| Keep the grid size | Canvas > Fetch | off | - | fetch | N | **not saved** (sent per request) | Server key `projection.maintain_dimensions` exists but is never written |
| Clear cached downloads | Canvas > Fetch | action | - | fetch | N | - | |
| Combine layers | Canvas > Composite | off | - | print (composite height) | maybe | `composite.enabled` | **Not in REGION_DEFAULTS**; also switched on by Rivers & lakes rows |
| Preview the combined map / Apply to the terrain | Canvas > Composite | action | - | print | maybe | - | |

### Edit: Borders

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Countries / States and provinces | Borders > View | on / on | - | display | N | **not saved** | |
| Country colour / State colour | Borders > View | #ff453a / #ffd60a | - | display | N | **not saved** | |
| Reload borders | Borders > Fetch | action | - | fetch | N | - | |

### Edit: Import layer (mesh)

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Upload STL/OBJ / Browse Library | Mesh > Fetch > Import a mesh | action | - | fetch | N | - | |
| Up axis | Import a mesh | z | - | print (imported height) | N | **not saved** | |
| Resolution (m/px) | Import a mesh | from box, else 5.0 | m/px | print | N | **not saved** | |
| Gap fill | Import a mesh | none | - | print | N | **not saved** | |
| Auto / Preview / Register / Apply to DEM | Import a mesh | action | - | print | N | - | |
| Plate / Pack | Mesh > Composite > Plate registration | empty | - | print | N | **not saved** (plate `.location.json`) | |
| Align pack / Place + verify | Plate registration | action | - | print | N | - | |
| Street placement / Tile correction | Plate registration | on / on | - | print | N | **not saved** | |

### Edit: Trails

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Ski pistes / Hiking paths / Ski areas | Trails > View | on / on / on | - | display | N | `trails.show_ski/_hiking/_areas` | **Not in REGION_DEFAULTS** (whole `trails.*`). Separate from Composite pistes/paths switches |
| Colour pistes by difficulty | Trails > View | off | - | display | N | `trails.color_by_difficulty` | |
| Piste colour / Path colour | Trails > View | #28bee6 / #eb8228 | - | display | N | `trails.ski_color/hiking_color` | |
| Trail data | Trails > Fetch | all | - | fetch | N | `trails.source` | |
| Own resolution | Trails > Fetch | 600 | px | fetch | N | `trails.dim` (falls back to `dem.dim`) | |
| Trail width | Trails > Fetch | 8 | m | fetch / print | N | `trails.width_m` | |
| Reload / Clear trails | Trails > Fetch | action | - | fetch | N | - | |
| Raised by | Trails > Composite | off, raised 0.3 | mm | print | maybe | `city.trails_layer` | Same input as Extrude Layers > Trails |
| Relief on the map | Trails > Composite | -2.0 | m | print (composite) | N | `trails.relief_m` | |
| Combine trails / Pistes / Paths in the combined map | Trails > Composite | on / on / on | - | print (composite) | N | **not saved** | |
| Trails weight | Trails > Composite | 0 | x | print (composite) | N | **not saved** | |

### Edit: Buildings & roads (city)

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Colour buildings by | City > View | inherit | - | display | N | **not saved** | |
| Show buildings / roads / water | City > View | on / on / on | - | fetch (which layers) | maybe | `city.layers` | Separate from Composite and Extrude Layers on/off switches |
| Building / Road / Water colour | City > View | #c8b89a / #cc8844 / #4488cc | - | display | N | **not saved** | |
| Own resolution | City > Fetch | 200 | px | fetch | N | **not saved** | |
| Outline tolerance | City > Fetch | 3 | m | fetch / print | N | `city.simplify_tolerance` | **Mismatch:** server 0.5 |
| Smallest building | City > Fetch | 5 | m2 | fetch / print | N | `city.min_area` | |
| Floor height | City > Fetch | 3.5 | m | print (heights) | N | **not saved** | |
| Building heights table | City > Fetch | action | - | display | N | - | |
| Reload / Clear buildings & roads | City > Fetch | action | - | fetch | N | - | |
| Buildings / Building height | City > Composite | on, 1.0 | x | print | Y | `city.building_scale` | Same input as Extrude Layers > Buildings |
| Roof shapes (Auto / Off) | City > Composite | auto | - | print | N | `city.roof_shapes` | Inventory shows it under "Building height" |
| Level ground under buildings | City > Composite | on | - | print | N | `city.level_ground` | **Not in REGION_DEFAULTS** |
| Trees | City > Composite | on | - | print | N | `city.trees` | **Not in REGION_DEFAULTS** |
| Roads (Raised / Engraved) | City > Composite | on, raised, 0.4 | mm | print | N | **not saved** | Same as Extrude Layers > Roads |
| Water / Rail / Parks / Walls | City > Composite | on; 1.0 mm / 0.3 / 0.2 / x1.0 | mm, x | print | N | **not saved** | Same as Extrude Layers rows |
| Road cut on the map | City > Composite | 0.5 | m | print (composite) | N | **not saved** | Third road depth |
| Water cut on the map | City > Composite | 3 | m | print (composite) | N | **not saved** | Third water depth |
| Wall height on the map | City > Composite | 1 | x | print (composite) | N | **not saved** | Separate from Layers walls amount |
| 3D city: road depth | City > Composite | 0.0 | m | print | N | `city.road_depression_m` | |
| 3D city: water offset | City > Composite | -2.0 | m | print | N | `city.water_depression_m` | |

### Edit: Satellite

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Own resolution | Satellite > Fetch | 600 | px | fetch | N | `satellite.dim` | |
| Reload / Clear satellite image | Satellite > Fetch | action | - | fetch | N | - | |
| Colour the 3D model | Satellite > Composite | off | - | display (viewer) / print colour | maybe | client only | Same ref as Extrude More > 3D view > Colours |
| Trees from the image | Satellite > Composite | on | - | print (composite) | N | **not saved** | |
| Tree height | Satellite > Composite | 5 | m | print (composite) | N | **not saved** | Same label as Land cover Tree height (8 m), different slider |
| Tree weight | Satellite > Composite | 0 | x | print (composite) | N | **not saved** | |

### Edit: Land cover

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Land-use colours (13 classes, Apply, Reset) | Land cover > View > Land-use colours | class table | - | display | N | client only (`appState.landCoverConfig`) | |
| Own resolution | Land cover > Fetch | 600 | px | fetch | N | `esa.dim` | |
| Sharpen edges | Land cover > Fetch | on | - | fetch | N | `esa.refine` | |
| Reload land cover | Land cover > Fetch | action | - | fetch | N | - | |
| Raise trees and built-up | Land cover > Composite | on | - | print (composite) | N | **not saved** | |
| Tree height | Land cover > Composite | 8 | m | print (composite) | N | **not saved** | See Satellite Tree height |
| Land cover weight | Land cover > Composite | 0 | x | print (composite) | N | **not saved** | |

### Edit: Rivers & lakes

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Colour rivers by (Depth / Size) | Water > View | depth | - | display | N | **not saved** | Not the carve depth despite the label |
| River lines | Water > View | off | - | display | N | `view.river_lines` | **Not in REGION_DEFAULTS** (presets.js `_dv` warns) |
| Big only / Most / All | Water > Fetch | Most (order 3) | order | fetch | maybe | `hydrology.min_order` | |
| River data | Water > Fetch | hydrorivers | - | fetch | N | `hydrology.source` | |
| Water areas from | Water > Fetch | esa | - | fetch | N | `water.dataset` | |
| Own resolution | Water > Fetch | 600 | px | fetch | N | `water.dim` | |
| Reload / Clear rivers & lakes | Water > Fetch | action | - | fetch | N | - | |
| River depth | Water > Composite | 0.5 | mm | print | maybe | `composite.river_depth_mm` | Replaces server `hydrology.depression_m` (-5.0), which nothing reads |
| River width | Water > Composite | 1.0 | x | fetch / print | N | `hydrology.width_scale` | Fetch field shown again under Composite; changing it reloads |
| Smooth river channels (Auto / On / Off) | Water > Composite | auto | - | print | N | `composite.vector_rivers` | |
| Shallowest smooth river | Water > Composite | 0.1 | mm | print | N | `composite.vector_rivers_min_depth_mm` | |
| Rivers | Water > Composite | off | - | print | maybe | `composite.rivers` | Turns on Combine layers |
| Depth from flow | Water > Composite | 1 | x | print | N | `composite.river_depth_scale` | Second river depth control |
| Lakes | Water > Composite | off | - | print | N | `composite.lakes` | |
| Smallest lake | Water > Composite | 1 | ha | print | N | `composite.lake_min_area_ha` | |
| Sea and lakes from ESA | Water > Composite | off | - | print | N | `composite.water` | |
| ESA water depth | Water > Composite | 5 | m | print | N | **not saved** | |
| ESA water weight | Water > Composite | 1 | x | print | N | **not saved** | |

### Edit: Final height

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Colours | Final height > View | gray | - | display | N | **not saved** | Third colour-map control (Terrain View, 3D view) |

### Edit: panel chrome (not in the JSON as settings, but persisted)

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| View / Fetch / Composite tab, Show advanced | Edit panel | View, advanced hidden | - | display | N | localStorage `map2stl_editPanel` | |
| Layers panel collapsed / compact | Edit layers panel | expanded | - | display | N | localStorage `map2stl_editLayersCollapsed`, `_Compact` | |
| Panel widths | Settings / city table panel | - | px | display | N | localStorage `map2stl_settingsPanelWidth`, `map2stl_cityTablePanelWidth` | |
| View rotation | 2D viewer | 0 | deg | display | N | localStorage `map2stl.viewRotation` and `view.rotation` | Two stores for one value |

### Explore: region editor and sidebar

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Name | Region editor | region name (required, max 128) | - | label | Y | region record `name` | |
| Group | Region editor | region label or "" | - | display (grouping) | maybe | region record `label` | UI "Group", field `label` |
| Tags | Region editor | region tags | - | display (filter) | N | region `tags`, `tags_auto`, `tags_removed` | Also written by Region tags dialog |
| North / South / East / West | Region editor > Bounds | saved bounds | deg | fetch (extent) | Y | region record | |
| Save / Delete region | Region editor | action | - | - | Y | - | |
| Region notes | Region editor > More settings > Notes | "" | - | none | N | server (`saveNotes`); old localStorage `map2stl_regionNotes` kept as fallback | |
| Map style | Explore map menu | osm-topo | - | display | maybe | localStorage `map2stl_mapStyle` | |
| Terrain overlay / opacity / Gridlines / Labels | Explore map menu | off / 70 / on / off | % | display | N | **not saved** | |
| Search, scope, continent, category filters | Sidebar region list | "", In view, all, all | - | display | Y | **not saved** | |
| Show region boxes | Sidebar + Regions menu | on | - | display | N | **not saved** | Two controls for one value |
| Sidebar wide / normal / hide | Sidebar | expanded | - | display | N | **not saved** | |
| Regions Export / Import | Regions menu | action | - | - | N | - | |

### Header dialogs

| Setting | Where | Default | Unit | Effect | Beginner? | Stored in | Duplicates / notes |
|---|---|---|---|---|---|---|---|
| Earth Engine auth (start, code, submit) | Keys & data folders | "" | - | fetch | N | server EE credentials | Dialog title reads "Service Authentication", menu says "Keys & data folders" |
| OpenTopography API key | Keys & data folders | "" | - | fetch (DEM source) | maybe | server `config.json` `opentopo_api_key` (env first) | Changes the default `dem.dem_source` |
| Local SRTM tile folder (+ Browse) | Keys & data folders | "" | - | fetch (`local` source) | N | server config `tile_store` | |
| Keys banner Set up / dismiss | Header banner | shown | - | display | maybe | sessionStorage `map2stl_keysBannerDismissed` | |
| Find ski areas | Region tags | action | - | writes region tags | N | server region tags | |
| Show in Explore | Region tags | action | - | display | N | - | |
| Add key / Retry | Diagnostics | action | - | - | N | - | |
| Settings JSON editor (Reload from form / Apply) | Diagnostics | loaded from the form | - | print (all settings) | N | region settings | A second editor for every region setting |

### Duplicates and mismatches

Client paths relative to `app/client/static/js/`; server defaults in `app/defaults.py`.

**Client default differs from REGION_DEFAULTS**
1. Base: client 5 mm (`vue/components/views/model/SizeCard.vue:80`, `useModelView.ts:28`) vs `export.base_height` 10.0 (`app/defaults.py:57`).
2. Fit height: client 20 mm (`vue/components/views/model/MoreSection.vue:22`, `useModelView.ts:27`) vs `export.model_height` 30.0 (`app/defaults.py:56`); the client's own fallback in `dem-main.js:667` is 30.
3. Columns / Rows: client 3x3 (`vue/components/views/model/PiecesCard.vue:23,26`) vs `split.split_cols/rows` 4 (`app/defaults.py:73-74`).
4. Knob width / depth: client blank = Auto (`PiecesCard.vue:88,92`) vs 20 / 8 mm (`app/defaults.py:75-76`); `modules/ui/presets.js:361-362` fills a missing value with the server number, so Auto is lost after a reload.
5. Colormap: client `rainbow` selected (`vue/components/dem/VisualizationSection.vue:139`) vs `view.colormap` `terrain` (`app/defaults.py:36`); `presets.js:543` applies only a saved value.
6. Outline tolerance: client 3 m (`vue/components/dem/FetchLayersSection.vue:156`) vs `city.simplify_tolerance` 0.5 (`app/defaults.py:84`).
7. Lay out on plates: checked in HTML (`PiecesCard.vue:55`) but `modules/export/export-handlers.js:350` falls back to false.

**Server key exists, client never saves it**
- `export.z_mode`, `export.median_size` (Vertical, Smoothing; `MoreSection.vue:26,33`): sent per request, not collected by `presets.js`.
- `projection.maintain_dimensions` (Keep the grid size; `ProjectionSection.vue:36`): `presets.js:307-310` writes only projection and clip.
- `hydrology.depression_m`, `scale_m`, `order_exponent` (`app/defaults.py:101-103`): no control; river depth is `composite.river_depth_mm` instead (`presets.js:398` calls them gone).
- `export.floor_val` (`app/defaults.py:64`): no control.

**Saved by the client, missing from REGION_DEFAULTS**
- `split.tabs_per_edge` (`presets.js:366`); `trails.*` and `composite.*` blocks (fallbacks hard-coded at `presets.js:411-432,443`); `view.river_lines`, grid opacity/colour/spacing keys (`modules/dem/grid-options.js:150-163`); `city.trees`, `city.level_ground`, `city.trails_layer`, `city.builtup_layer`.
- `_dv('view.river_lines')` and `_dv('city.enabled'/'city.mode'/'city.value')` at `presets.js:323,383-391` read missing paths and log "Server default missing" (`presets.js:214-219`).
- Client repeats server values as its own fallbacks instead of reading defaults (`regions.js:139-141`, `presets.js:552-553`).

**One value, two or more controls**
- Size > Height = More > Exaggeration / Fit height (`SizeCard.vue:177` writes `#exportExaggeration` or `#exportModelHeight`; `MoreSection.vue:19,22`).
- Size > Max size / Fill bed = More > Resolution (both write `#mmPerPixel`; `MoreSection.vue:16`).
- Two vertical multipliers that both reach the print: Edit Terrain > Height `dem.depth_scale` (`CompositeDemSection.vue:27`) and Extrude Exaggeration `export.exaggeration`. Terrain Height is also labelled "Depth" with a different tooltip (`CompositeDemSection.vue:26` vs `settings/layerGroups.ts:158`).
- Printer: Size card choice (localStorage `map2stl_bed`) vs Print view fixed `PRINT_BED` 220x220 (`modules/export/print-scale.js:135`); they can disagree.
- Building height: Extrude Layers > Buildings = Edit City > Composite > Building height (`settings/layerGroups.ts:254`, `CityLayersCard.vue:118`); a third `compositeBuildingScale` (default 1.0, `modules/layers/composite-dem.js:55`) is copied from it (`LayerSettings.vue:180`).
- Road depth, three values in two units: Layers Roads 0.4 mm (`CityLayersCard.vue:124`), Road cut on the map 0.5 m (`CompositeDemSection.vue:137`), 3D city road depth 0.0 m (`CompositeDemSection.vue:168`).
- Water depth, three values: Layers Water 1.0 mm (`CityLayersCard.vue:132`), Water cut on the map 3 m (`CompositeDemSection.vue:147`), 3D city water offset -2.0 m (`CompositeDemSection.vue:170`); plus river depth 0.5 mm and Depth from flow x1 (`CompositeDemSection.vue:72,76`).
- Walls: Layers walls x1 (`CityLayersCard.vue:121`) vs Wall height on the map x1 (`CompositeDemSection.vue:157`).
- Trails: Edit Trails > Raised by = Extrude Layers > Trails (`CityLayersCard.vue:127`); View pistes/paths vs Composite pistes/paths are separate switch pairs (`LayerDisplaySections.vue:57-58`, `CompositeDemSection.vue:246,249`).
- Tree height, same label, two sliders: Satellite 5 m (`CompositeDemSection.vue:219`), Land cover 8 m (`CompositeDemSection.vue:201`).
- River width: Fetch field `hydroWidthFactor` shown again under Composite (`FetchLayersSection.vue:84`).
- Grid on/off: Canvas View switches and Grid & map options checkboxes drive the same ids (`settings/layerGroups.ts:119-122`, `VisualizationSection.vue:26,80,102`).
- Fit colours / Lowest / Highest: Terrain View rows and the legacy Elev Range row (`VisualizationSection.vue:148-160`).
- Combine layers: Canvas Composite switch, also turned on by Rivers & lakes rows (`settings/layerGroups.ts:211`, `vue/stores/editLayers.ts:89-93`).
- City layer on/off: Edit City View Show switches (`city.layers`, fetch), Edit City Composite switches and Extrude `cityLayer_*_enabled` (`presets.js:654-657`, `LayerSettings.vue:176-177`).
- Colour map, three controls: Edit Terrain View, Edit Final height View (gray, `DemSettingsPanel.vue:55`), Extrude 3D view Colours / Edit Satellite "Colour the 3D model" (same ref, `views/model/useViewerStyle.ts:16`).
- Every region setting is also editable as JSON in Diagnostics (`vue/components/layout/MainHeader.vue:296-301`).
- Show region boxes: sidebar button and Regions menu checkbox (`SidebarPanel.vue:11`, `RegionsMenu.vue:12`).
- View rotation: localStorage `map2stl.viewRotation` and region `view.rotation` (`modules/layers/view-rotation.js:18`).

**Naming**
- Keys dialog: menu "Keys & data folders", title "Service Authentication" (`MainHeader.vue:75,353`).
- Bottom bevel / `chamfer_mm`; Group / `label`; Roof shapes shown under "Building height".
- localStorage prefix mixes `map2stl_` and `map2stl.` (`useSlice.ts:40`, `view-rotation.js:18`).

### Counts

| Tab | Settings (rows) | Beginner Y | maybe | N |
|---|---|---|---|---|
| Extrude | 72 | 15 | 16 | 41 |
| Edit (incl. 4 panel-chrome rows) | 108 | 1 | 14 | 93 |
| Explore | 12 | 4 | 2 | 6 |
| Header dialogs | 8 | 0 | 2 | 6 |
| **Total** | **200** | **20** | **34** | **146** |

Rows group tightly bound controls (e.g. on / mode / amount of one layer), so the control count in the JSON is higher.
51 settings rows are not saved per region and reset on reload (marked **not saved**).

## Step 8: usage evidence (`output/usage/*.jsonl`)

### 0. Log and caveats
| Item | Value |
|---|---|
| Range | 2026-09-30 to 2026-12-24 (21 daily files, 23 distinct UTC days) |
| Events | 23,426 (api 10,795; toast 3,872; change 3,035; page 2,990; click 1,649; region 302; bbox 309; dem 456; error 18) |
| Sessions (one = one page load) | 261; 207 had a click/change/region/dem; 54 only loaded/hid the page |
| Who | **One user, the developer**, mostly testing builds, so counts show what was exercised, not what a beginner needs |

Read the counts with these in mind:
- **"change" includes programmatic events.** Settings restore on region load fires `change` (dt <= 5 ms after another event). Example: `viewerColormap` has 212 raw changes in 45 sessions, but only 8 in 5 sessions are human-paced.
- **"User-like"** below means a change with dt >= 100 ms since the previous event. Raw counts are shown where they differ.
- **Tab** is taken from the control's container, because tab clicks miss Ctrl+1/2/3 and auto-switches.
- **The UI changed during the period.** Older labels (legacy panels) appear next to the new Vue cards.
- Sessions often carry several regions (Granada, Breckenridge, Europa, Amazon, Colombia dominate).

### 1. Controls changed, by tab (change events: user-like count / sessions; raw in brackets)

### 1a. Extrude (most important)
| Group | Controls seen | User-like / sessions | Raw / sessions | Notes |
|---|---|---|---|---|
| Print view (viewer toggles) | Show Railways/Trees/Buildings/Parks/Terrain, rNcM piece toggles, Layer, Explode in mm, Height ramp, Colour layers by, travel moves | **62 / 12** | 64 / 12 | Most-used Extrude group; mostly debugging the viewer |
| 3D view | viewerWireframe 15/6, "3D view options" card 13/7, viewerNormals 9/4, viewerColormap 8/5 (212 raw), AutoRotate 2, SatRoofs 2 | 49 / 10 | 260 / 48 | Colormap raw is auto-set on load |
| Pieces / puzzle | Puzzle details 9/3, splitKnobShape 3/2, splitCols/Rows (7/7 and 4/4), knob width/depth/clearance, puzzleEnabled 3/3 (41 raw) | 21 / 8 | 218 / 170 | `cityPuzzleEnabled` is auto-set True on every city load (136 raw, 95 sessions) |
| Size | modelSizeInput 9/4, modelWidthSlider 8/5 (+2), exportModelHeight 1 | 17 / 9 | 18 / 9 | Size is touched in about 4% of sessions |
| City layers | trails/builtup/green: on-off, mode, amount; per-layer toggles | 14 / 8 | 755 / 93 | Raw is the auto-default on city load (e.g. builtup 78 in 69 sessions); real use is `cityLayer_green_value` 5/4 and a few toggles |
| Vertical & surface | section opened 7/4, exportSeaLevelCap 2/1 | 9 / 4 | 9 / 4 | |
| Height | modelHeightSlider 5/4, exportExaggeration 4/3 | 5 / 4 | 9 / 4 | |
| Resolution mm/px | mmPerPixel | 4 / 4 | 41 / 28 | Raw is auto |
| Cross-section | cut card (name, new cut, save) | 2 / 2 | 2 / 2 | "Model score" opened 2x, no setting changed |
| Printer | bedSizeSelect | 2 / 1 | 2 / 1 | Only one session ever picked a printer bed |
| Formats | downloadSTL/OBJ buttons | 0 | 0 | Download used the zip button (see section 4) |

More-card section opens (clicks): Vertical & surface 5 (4 sessions), Engraving & contours 3 (2), 3D view 3 (2), Cross-section 2 (1), Model score 2 (1), "Hide every section below" 1. Pieces card 22 clicks (17 sessions); Split now 11 (11), Print 11 (8), Slice 8 (6). Colour-mode buttons: "One colour per layer" 49 (21), "Drape satellite" 44 (14), "Colour by height" 21 (12).

### 1b. Edit (layer cards, DEM settings, hidden legacy panels)
| Control | User-like / sessions | Raw / sessions |
|---|---|---|
| paramProjection (legacy panel) | 121 / 6 | 133 / 10 |
| "Projection" in layer card | 38 / 13 | 38 / 13 |
| Colour pistes by difficulty / trailsColorByDifficulty | 16 / 2 | 18 / 3 |
| hydroMinOrder (min river order) | 30 / 3 | 49 / 6 |
| Colour buildings by, True grid, Pixel grid, Detail, Show buildings | 7/5, 6/4, 6/2, 6/3, 6/2 | same |
| composite*Enabled (DEM merge flags, legacy) | 2-9 / 1-3 | 23-81 / 12-53 (auto) |
| Satellite / Land cover / Rivers / Trails / Buildings "in the model" switches | 18 / 18 sessions (sat), 37 / 15 (land cover), 50 / 17 (rivers) | not human-paced (clicks on the layer rows: 17-38 each) |
| layerBuildingsColor, layerRoadsColor (colour picker drags) | 9 / 1 | 145 / 1 |
| Opacity sliders (layerOpacity_*, "opacity on the map") | 1-3 each | |
Edit layer-row clicks: Buildings & roads 38 (6 sessions), Rivers & lakes 37 (12), Satellite 32 (11), Land cover 27 (11), Trails 20 (11), Canvas row 12 (10). Load DEM 46 clicks (42 sessions); Load Hydrology 40 clicks (5).

### 1c. Explore (for contrast)
coordSearch 51 / 41 sessions, coordCategoryFilter 9 / 6, mapTileLayerExplore 13 / 2, borders colour 8 / 1, map-settings toggles (labels, gridlines, terrain overlay) 2 each / 1. "Load DEM for X" button: 46+ clicks across about 40 sessions.

### 2. Changed then reverted (A to B to A, same session, user-like)
| Control | Reverts | Sessions |
|---|---|---|
| Edit: Colour pistes by difficulty | 12 | 1 |
| Edit: hydroMinOrder | 10 | 2 |
| Edit: Hiking paths, Pixel grid, Show water, Show roads, Countries | 4, 3, 2, 2, 2 | 1 each |
| Edit: paramProjection, Projection | 4 + 2 | 3 + 2 |
| Extrude 3D view (viewerWireframe 4, Normals 2, "3D view options" 2, Colormap 1) | 9 | 6 |
| Extrude print view (Show Railways 4, Show Trees 2, rNcM toggles 2) | 8 | 3 |
| Extrude pieces (Puzzle details 3) | 3 | 2 |
| Extrude vertical & surface | 1 | 1 |
| Extrude size, height, printer, base | 0 | 0 |
Reset clicks: Reset view (viewerResetCamera) 3 in 3 sessions; Turn view back to north 3 in 3; Reset elevation curve 4 in 3; "Back to equal pieces" 2 in 2. Extrude values are rarely set back, because few are changed at all. Nearly all reverts are on/off toggles of view options.

### 3. Known Extrude ids never seen in the log (clicks or changes)
| Area | Ids |
|---|---|
| Vertical & surface | exportBaseHeight, exportZMode, exportMedian |
| Engraving & contours | exportContours, exportContourInterval, exportContourStyle, exportEngraveLabel, exportLabelText, puzzleEngrave |
| Cross-section | crossSectionAxis, crossSectionThickness, crossSectionValue, crossSectionMidBtn, downloadCrossSectionBtn |
| Printer | bedCustomW, bedCustomH |
| Formats | downloadSTLBtn, downloadOBJBtn |
| Pieces / puzzle | puzzleLayout, splitChamfer, splitCornerRadius, splitTabsPerEdge, cityPieceMm |
| City layers | cityCoarseBuildings, cityLayer_trails_depth |
| 3D view | viewerSolidPreview |
Touched at most once or twice: bedSizeSelect, exportSeaLevelCap, viewerAutoRotate, viewerSatRoofs, exportExaggeration (4/3), splitClearance, splitKnobWidth, splitKnobDepth. Never changed but opened: Model score.
(Id list taken from the model view Vue cards in `views/model`. A control may be unused because it is new, not because it is unwanted.)

### 4. Funnel (sessions with any interaction = 207)
| Stage | Sessions | Evidence used |
|---|---|---|
| Selected a region | 199 | region event, or Edit X, or Load DEM button |
| DEM loaded | 189 | dem event |
| Opened Edit | 67 by tab click (136 by any Edit-panel or DEM-load activity) | tabEdit click |
| Opened Extrude | 66 by tab click (192 by any Extrude-panel or export/preview call) | tabExtrude click |
| Model built (POST export/start) | 102 (208 calls) | auto-runs when the model view opens, so not a deliberate export |
| Explicit download / slice / fit test / Cura | 9 (download buttons 3, slice 6, fit test 2, Cura 1) | one export/download in the log |

Where sessions with interaction end (tab clicks only; hidden-tab quits dominate):
| End state | Sessions | Median length | Last tab |
|---|---|---|---|
| Explore only, no tab click | 116 | 7 min | Explore (many are auto-load or Extrude-restored, so they overstate Explore) |
| Edit, never Extrude | 20 | 5.7 min | Edit 18 |
| Extrude, no download | 62 | 14.4 min | Extrude 44, Edit 13, Explore 5 |
| Downloaded or sliced | 9 | 11.4 min | Extrude 3, Explore 4, Edit 2 |

Last action before a session ends (most common): background API calls (`cities/raster` 35, `export/start` 21, region settings PUT 42, `terrain-height` 11, `dem-merge` 8). Human last steps are `tabEdit` 5, `tabExtrude` 4, piece-cut toggles 4, `cityLayer_builtup_value` 5. Median idle before the end is 36-143 s, and 173 of 183 sessions ended on a page "hidden" event, so users abandon by switching away, not by closing in a crash.

Waits and errors in the last 2 minutes of sessions that did not download:
| Signal | Count |
|---|---|
| Earth Engine not authenticated (water mask / ESA land cover / "Failed to load"), HTTP 500 | about 25 toasts, 38 + 28 HTTP 500 over the whole log |
| Slow (>= 5 s) `export/terrain-height`, `export/preview`, `dem-merge`, `esa-land-cover`, `trails` | 14, 7, 10, 9, 5 |
| `POST /api/print/slice` 404 | 3 sessions |
| Typical long calls (median / max) | export/preview 3.4 s / 36 s; cities/raster 1.6 s / 49 s; export/start 0 s / 7.5 s |
JS errors, whole log: `reading 'baseVal'` 7, `unitMode is not defined` 3, DEM region too large (OpenTopography) 4.

## Step 9: regrouping proposal (for approval; nothing built)

### Rule conflict to settle first

The plan says "beginner first, tools in Settings". The project appendix (`docs/design-guidelines.md`,
"Settings") says there is **no separate Settings panel and no Beginner / Custom / Everything
mode** (user, 2026-10-02): Extrude's right panel ends with a "More" card, one row per optional
section, opened in place, one at a time. The appendix wins, so the mockups keep that model and
apply "beginner first" inside the panel: the first screen holds only what a first print needs,
everything else is one More row away, and expert rows carry an ADVANCED tag. A slide-in Settings
sheet with a Mode switch was not mocked; say if you want it as an alternative.

### Proposed Extrude panel, grouped by the user's goal

| Group | Rows (beginner first) | Replaces today |
|---|---|---|
| **Printed size** (summary) | W × D × H mm, ground size and scale, fit line ("✓ One piece on the Ender bed" or "⚠ Larger than the bed: 9 pieces" with *Fit the bed / Keep size, 9 pieces*) | Printed size card; viewer debug line `bed … model larger` |
| **Size on the bed** | Printer ›; Longest side (slider + mm, with *Fill the bed / Custom / Pieces…*); Area (whole region / cut) › | Printer, Max size, Fill bed, More › Resolution (same field), Cut card |
| **Height** | Relief (mm, true-scale factor shown beside it); Base thickness (mm) | Size › Height, Base; More › Exaggeration and Fit height (same fields) |
| **Layers** (towns only) | Buildings, Roads, Water; "+ Rail, trails, parks, built-up" row; Street View heights moves into Buildings | Layers card; Building heights card |
| **Download** | 3MF / STL / OBJ; one button "Download {format}" (+ " · N pieces (.zip)"); Check before printing › | Download card, Check before printing bar |
| **More ›** Pieces & joints | Split, grid, cut lines, joints sub-page, lay out on plates, fit-test joint | Pieces view (unchanged; still reachable from the viewer's Pieces switch) |
| **More ›** Detail & surface | Smoothing; Height mode (ADVANCED); Flat sea (ADVANCED); Simplify flat areas (ADVANCED); Detail as a link to Edit › Canvas | More › Vertical & surface (minus the three duplicates); Solid mesh moves to 3D view |
| **More ›** Label & contours | Engrave label + text; contours, interval, style | More › Engraving & contours |
| **More ›** 3D view | Colours, wireframe, normals, auto-rotate, solid mesh, mesh statistics (the old debug line) | More › 3D view, viewer Colours ▾ and Ramp (three colour controls → one), second Reset view |
| **More ›** Tools | Cross-section, Model score, Recreate from export | Same three, unchanged |

Viewer: fit chip and scale chip top-left; Model / Pieces / Print top-right; colours, reset view and
view options in the bottom-right corner (guideline §2 Designer: "view controls in a corner").

**Capability check (guideline §1.3):** every control in the Extrude tables of step 7 has a row
above. Only duplicates are removed: Resolution (= Longest side), Exaggeration and Fit height
(= Relief), the second and third colour pickers, the second Reset view, and two of the three scale
readouts.

### Edit: Buildings & roads › Composite

One print value per feature in signed print mm, the same value the Extrude Layers card shows;
the map-only depths (metres on the 2D height map) go behind ADVANCED as one row. This removes the
three-places road and water depth (step 7 "Duplicates and mismatches").

### Mockups (1300×820, headless Edge; sources in `mockups/src/`)

| File | Shows |
|---|---|
| [m1-extrude-default.png](ux-2026-12-31/mockups/m1-extrude-default.png) | Extrude, big region, first screen: summary, Size on the bed, Height, Download all above the fold |
| [m2-extrude-more.png](ux-2026-12-31/mockups/m2-extrude-more.png) | The More card with "Detail & surface" opened in place, ADVANCED tags, duplicates gone |
| [m3-extrude-town.png](ux-2026-12-31/mockups/m3-extrude-town.png) | Town region: the bed decision asked (U1), Layers group, format-named button (U2), plain offline error (U6) |
| [m4-edit-city-composite.png](ux-2026-12-31/mockups/m4-edit-city-composite.png) | Edit › Buildings & roads › Composite with one print depth per feature (U5) |

The 3D model in m1–m3 is a crop of the real viewer from this session's screenshots (guideline 1:
the result rendered for real); its baked-in labels (W/D mm, colour bar) are the app's own.

### Not done (step 10 waits for approval)

- No code. Step 10 builds the approved grouping and updates `tests/e2e/__screenshots__` and
  `tests/e2e/settings_inventory.json` in the same change, then retakes `docs/guides/` screenshots.
- Optional with the user: an open card sort of the ~70 Extrude setting names, and a tree test
  ("where would you change the base thickness?") on this grouping.
