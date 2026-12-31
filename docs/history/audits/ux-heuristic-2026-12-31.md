# UX review, phase 1: heuristics, walkthrough, states, keyboard and zoom (2026-12-31)

Phase 1 (steps 3–6) of [F-UXREVIEW](../../plans/active/F-UXREVIEW-design-review-methods.md):
an expert review of the browser app's three tabs and their settings screens, before any change.
Phase 2 (settings inventory, usage evidence, regrouping mockups) is in
[settings-inventory-2026-12-31.md](settings-inventory-2026-12-31.md).

## How it was run

- Build: `npm run build` on branch `arch-improvements` (= master, 8d5c2675).
- Server: `uvicorn app.server.server:app` with `MAP2STL_TEST_MODE=1` (deterministic DEM),
  `MAP2STL_OFFLINE=1`, a scratch `MAP2STL_CACHE`, a throwaway `MAP2STL_DB_PATH` and
  `MAP2STL_USAGE_DIR`; regions seeded with `tests/e2e/conftest.py::SEED_REGIONS` (16 boxes of
  ~50 km plus the 5 km "ZZ E2E Town"). Same setup as the e2e suite.
- Browser: headless Edge via Playwright at 1300×820, map tiles stubbed. Screens reached with
  `tests/e2e/screens.py::open_screen`; walkthrough, states, keyboard and zoom by scripts kept in
  the session scratchpad (not committed).
- Not exercised: anything needing the network (Earth Engine, OSM, Google 3D, OpenTopography,
  Street View), Autosave / Auto register / Solve. With the network off, the town region shows the
  offline path of the city pipeline, which is itself a finding.
- Screenshots: [ux-2026-12-31/](ux-2026-12-31/) (39 PNGs, 1.2 MB, palette-reduced).

Severity: 0 not a problem · 1 cosmetic · 2 minor · 3 major (fix before the next round of users)
· 4 catastrophe. Heuristics: H1 visibility of status, H2 match with the real world, H3 user
control, H4 consistency, H5 error prevention, H6 recognition over recall, H7 flexibility,
H8 minimalist design, H9 error recovery, H10 help.

## Top findings (severity 3)

| # | Finding | Heuristic | Screens | Proposed fix |
|---|---|---|---|---|
| U1 | **The default size never fits the default printer.** Every new region opens at Max size 600 mm on the Ender 220×220 bed, so it is silently split into 3×3 pieces. The only signal is "Printed in 3 × 3 pieces" and a small orange `bed 220×220 mm — model larger` in the viewer's debug text. | H5, H1 | [h05](ux-2026-12-31/h05-extrude.png), [h06](ux-2026-12-31/h06-extrude-panel.png) | Start at "Fill the bed". When the size exceeds the bed, ask: "Fit the bed (1 piece) / Keep size, 9 pieces" ([mockup m3](ux-2026-12-31/mockups/m3-extrude-town.png)). |
| U2 | **The Download button ignores the chosen format.** With 3MF selected and a model larger than the bed the button reads "⬇ Download puzzle (.zip)"; a town reads "Download model + pieces (.zip)"; STL that fits reads "Download STL". | H4, H1 | [h06](ux-2026-12-31/h06-extrude-panel.png), [h10](ux-2026-12-31/h10-extrude-town-panel.png) | One label rule: "Download {format}" plus " · N pieces (.zip)" when split. |
| U3 | **"Height" means three things.** Size card Height shows "30 mm of relief" on a big region and "true scale ×1.0" on a town (a hidden Auto z-mode switches its meaning); More › Vertical & surface repeats it as Exaggeration *and* Fit height; Edit › Terrain › Composite "Height 0.5 ×" (`dem.depth_scale`) is a fourth vertical multiplier that also reaches the print. | H4, H2 | [h06](ux-2026-12-31/h06-extrude-panel.png), [h07](ux-2026-12-31/h07-extrude-vertical-surface.png), [h16](ux-2026-12-31/h16-edit-terrain-composite.png) | One Relief slider in mm with the true-scale factor shown beside it; z-mode becomes an ADVANCED row; rename the Edit one "Height-map exaggeration (preview)" or fold it in. |
| U4 | **Edit does not load the terrain; Extrude does.** Opening Edit with a region selected shows "Select a region, then load terrain data to begin" and a Load DEM button. Extrude builds the model unasked. | H1, H4, H2 | [h03](ux-2026-12-31/h03-edit-before-load.png), [w01](ux-2026-12-31/w01-town-edit-no-autoload.png) | Load the terrain when Edit opens with a region, as Extrude does; if a manual step stays, say "Load the terrain for E2E Region 00". |
| U5 | **Road and water depth are each set in three places, in two units and two signs.** Edit › Buildings & roads › Composite: "Road cut on the map 0.5 m", "3D city: road depth 0 m", "Water cut on the map 3 m", "3D city: water offset −2 m"; Extrude › Layers: roads "raised 0.4 mm", water "cut 1 mm". | H4, H2 | [h11](ux-2026-12-31/h11-edit-city-composite.png), [h10](ux-2026-12-31/h10-extrude-town-panel.png) | One print value per feature in print mm, signed, shown in both tabs; map-only depths behind ADVANCED ([mockup m4](ux-2026-12-31/mockups/m4-edit-city-composite.png)). |
| U6 | **Network failures show developer text.** Town Extrude: the status footer reads "finished model failed: Network access to planetarycomputer.microsoft.com is disabled: MAP2STL_OFFLINE is set. Unset MAP2STL_OFFLINE…", with no toast or banner. Offline DEM: "Failed to load DEM: Failed to fetch". Regions list: "Could not load regions: HTTP 500 Internal Server Error", with no retry. | H9, H1 | [w02](ux-2026-12-31/w02-town-extrude-offline-error.png), [s-offline-load-dem](ux-2026-12-31/s-offline-load-dem.png), [s-explore-regions-failed](ux-2026-12-31/s-explore-regions-failed.png) | Plain sentence + next step + Try again, in the non-blocking banner; keep the raw text behind "Details". |
| U7 | **Slow loads look empty or idle.** With 6 s latency the region list shows the empty state "Draw a region on the map to begin" while it is still loading; after Load DEM the Edit canvas stays blank for over 5 s with no spinner and the Terrain row still says "Not loaded yet". | H1 | [s-explore-regions-slow](ux-2026-12-31/s-explore-regions-slow.png), [s-edit-dem-slow](ux-2026-12-31/s-edit-dem-slow.png) | Distinct loading state (skeleton rows; "Loading the terrain…" in the canvas and the Terrain row) from the first click; empty state only after a successful empty answer. |
| U8 | **At 200 % zoom the Explore region list collapses.** At 650×410 CSS px the sidebar shrinks to one clipped row under the filter chips, and the "New region" button overlaps the map. Edit and Extrude stay usable but cramped (viewer buttons cover the readouts). | Accessibility (WCAG 1.4.10), H8 | [zoom200-explore](ux-2026-12-31/zoom200-explore.png), [zoom200-extrude](ux-2026-12-31/zoom200-extrude.png) | Below ~800 px width, stack list over map (as the phone rule in the appendix), and let the sidebar scroll as a whole. |

## All findings by screen

### Explore

| Finding | H | Sev | Screen | Fix |
|---|---|---|---|---|
| First visit: no region selected, map zoomed to the whole continent; the 17 regions are a few dots. No "start here". | H10, H1 | 2 | [h02](ux-2026-12-31/h02-explore-first-visit.png) | Zoom to the regions; a one-line hint over the map ("Pick a region or draw a box"). |
| "Load DEM" is the main button name. | H2 | 2 | [h01](ux-2026-12-31/h01-explore.png) | "Show terrain ›" (or "Open in Edit ›"). |
| Filter chips are clipped at the sidebar edge ("All reg…"). | H8 | 1 | [h01](ux-2026-12-31/h01-explore.png) | Wrap the chips or make the row scroll with a fade. |
| Header: the not-yet-visited "Edit" tab has a blue underline that reads as selected while Explore is active. | H4 | 1 | [h01](ux-2026-12-31/h01-explore.png) | Keep the "next step" hint, but not in the selection style. |
| Sidebar header icons (⋯, 👁, ⤢, ✕) have no visible labels. They do have aria-labels. | H6 | 1 | [h01](ux-2026-12-31/h01-explore.png) | Tooltips are there; fine for experts. |
| Load failed / slow / offline: see U6, U7. | | | | |

### Edit

| Finding | H | Sev | Screen | Fix |
|---|---|---|---|---|
| Edit opens empty with a region selected (U4). | H1 | 3 | [h03](ux-2026-12-31/h03-edit-before-load.png) | See U4. |
| Three toasts stack over the canvas after a load: "Loading DEM data…", "City layers skipped…", "DEM loaded (0m - 100m, 600x458, clip:on)". "clip:on" is jargon. | H8, H2 | 2 | [h04](ux-2026-12-31/h04-edit-after-load-toasts.png) | One status line; the skipped-city reason is already on the layer row. |
| Area readouts disagree: header 42.5 × 55.3 km, canvas footer 42.5 × 55.7 km. | H4 | 2 | [h04](ux-2026-12-31/h04-edit-after-load-toasts.png) | One function for the area label. |
| Road/water depths ×3 (U5). | H4 | 3 | [h11](ux-2026-12-31/h11-edit-city-composite.png) | See U5. |
| Rivers & lakes mixes units: River depth 0.5 mm, Shallowest smooth river 0.10 mm, ESA water depth 5 m. | H4, H2 | 2 | [h12](ux-2026-12-31/h12-edit-rivers-composite.png) | Print mm everywhere in Composite; ground metres only in Fetch. |
| Land cover: "Raise trees and built-up" is on but its weight is ×0, so it does nothing. | H4, H1 | 2 | screens baseline `edit-landcover-composite` | Default weight > 0, or switch off by default. |
| Canvas › Composite: "Apply to the terrain" is needed for land cover and trails, while rivers carve live. The mode is invisible elsewhere. | H1, H6 | 2 | [h13](ux-2026-12-31/h13-edit-canvas-composite.png) | Make all composite layers live, or show "Not applied" on the affected layer rows. |
| Water lowered by "0.05 × height" next to Height "0.5 ×": relative factors with no units. | H2 | 2 | [h16](ux-2026-12-31/h16-edit-terrain-composite.png) | State in print mm, with the factor as a hint. |
| Grid & map options sub-page uses old form controls (checkbox + select + colour chips), unlike the iOS rows around it. | H4 | 1 | [h14](ux-2026-12-31/h14-edit-grid-options.png) | Restyle as rows. |
| Plate registration error shows a raw Windows path and an env var. Power tool, so low. | H9 | 1 | [h15](ux-2026-12-31/h15-edit-plate-registration.png) | "No mesh library found. Set it in Keys & data folders." |
| City layer greyed out with the reason ("Area too large for city detail — limit 25 km"). | positive | 0 | [h03](ux-2026-12-31/h03-edit-before-load.png) | Keep. |

### Extrude

| Finding | H | Sev | Screen | Fix |
|---|---|---|---|---|
| Default size larger than the bed, silent puzzle (U1). | H5 | 3 | [h05](ux-2026-12-31/h05-extrude.png) | See U1. |
| Download label ignores the format (U2). | H4 | 3 | [h06](ux-2026-12-31/h06-extrude-panel.png) | See U2. |
| Height ×4 (U3). | H4 | 3 | [h07](ux-2026-12-31/h07-extrude-vertical-surface.png) | See U3. |
| Download sits below the fold at 1300×820; the first screen is summary, Cut and Size. | H1, H8 | 2 | [h05](ux-2026-12-31/h05-extrude.png) | Compact the cards so Download is on the first screen ([m1](ux-2026-12-31/mockups/m1-extrude-default.png)). |
| More › Vertical & surface repeats Size: Resolution (mm/px) is Max size, Exaggeration and Fit height are Height. | H4, H8 | 2 | [h07](ux-2026-12-31/h07-extrude-vertical-surface.png) | Remove the repeats ([m2](ux-2026-12-31/mockups/m2-extrude-more.png)). |
| Scale is printed three times and disagrees: Printed size 1 : 92,436, More 1 : 92,754. | H4 | 2 | [h06](ux-2026-12-31/h06-extrude-panel.png), [h07](ux-2026-12-31/h07-extrude-vertical-surface.png) | One scale, one computation. |
| Colours set in three places (viewer "Colours ▾", viewer "Ramp", More › 3D view › Colours); Reset view twice. | H4, H8 | 2 | [h05](ux-2026-12-31/h05-extrude.png), [h08](ux-2026-12-31/h08-extrude-more-sections.png) | View controls once, in the viewer corner (guideline: canvas view controls in a corner). |
| Debug readout in the viewer ("12,666 faces \| 458×600 pts \| adaptive ±0.038 mm, every 2 px ~69.9…"), cut off by the Reset view button. | H8 | 2 | [h05](ux-2026-12-31/h05-extrude.png) | Move to More › 3D view; keep a fit chip in the viewer. |
| More sections use old form styling: plain inputs, unstyled selects, 16 px colon labels in Cross-section, truncated selects in Model score ("Currer", "— no"). | H4 | 2 | [h08](ux-2026-12-31/h08-extrude-more-sections.png) | Restyle as rows (F-EXTRUDEPANEL style). |
| Cut card preview is a grey box with an outline, not the terrain. | H8 (guideline 1) | 2 | [h06](ux-2026-12-31/h06-extrude-panel.png) | Draw the height map in the cut preview. |
| Town: "Building heights › Street View heights" card sits above Layers and says "No Street View report covers this box". | H8 | 2 | [h10](ux-2026-12-31/h10-extrude-town-panel.png) | Move under Layers › Buildings; hide when no report covers the box. |
| Print view always uses a fixed 220×220 printer; the Size card printer is ignored there. | H4 | 2 | [h09](ux-2026-12-31/h09-extrude-pieces-joints-print.png) | Use the chosen printer. |
| Pieces view hides the Size card; Joints is a sub-page with seven numeric fields. | H6 | 1 | [h09](ux-2026-12-31/h09-extrude-pieces-joints-print.png) | Fine for an advanced view; keep. |
| No region: Size card shows "Max size 0 mm", "true scale ×1.0" for a model that does not exist. | H8 | 1 | [s-extrude-noregion](ux-2026-12-31/s-extrude-noregion.png) | Hide the cards; keep "Pick a region in Explore". |
| "Building mesh…" in the viewer while it builds; "Mesh build failed — see the status line below" on failure; "STL ready - 13,832 faces, watertight" after export (1.2 s). | positive | 0 | [w03](ux-2026-12-31/w03-extrude-building.png), [s-extrude-failed](ux-2026-12-31/s-extrude-failed.png), [w05](ux-2026-12-31/w05-stl-exported.png) | Keep. |

### Header dialogs and tool pages

Reviewed from the e2e baselines (`tests/e2e/__screenshots__/dialog-*`, `tool-*`); nothing above
severity 2. The keys dialog is called "Keys & data folders" in the menu and "Service
Authentication" in its own title (H4, sev 2). The tool pages are power tools (appendix: not part
of the Beginner view) and were not evaluated further.

## Step 4: cognitive walkthrough (first-time user)

Columns: will the user **know** what to do, **see** the control, **connect** it to the goal, see
**progress**. ✓ yes · ~ partly · ✗ no.

| Task / step | Know | See | Connect | Progress | Note |
|---|---|---|---|---|---|
| **1 Open a region and see terrain** | | | | | |
| Pick a region in the list | ✓ | ✓ | ✓ | ✓ | Row highlights; card at the bottom of the map. |
| Press "Load DEM" | ~ | ✓ | ~ | ✓ | "DEM" is jargon. Toast "Loading DEM data…"; none when slow (U7). |
| (alternative) click the Edit tab | ✓ | ✓ | ✗ | ✗ | Empty canvas says "Select a region" (U4). |
| See the terrain | ✓ | ✓ | ~ | ✓ | A 2D height map with three grids on by default; the 3D is a tab away. |
| **2 Add water and a city** | | | | | |
| Find Rivers & lakes in Layers | ✓ | ✓ | ✓ | ✓ | Footer hint: "👁 show on map · switch = in the print". |
| Turn its switch on | ✓ | ✓ | ✓ | ✓ | River areas show on the map within 5 s ([w07](ux-2026-12-31/w07-rivers-on.png)). |
| Add a city on a 50 km region | ✗ | ✓ | ✗ | – | Greyed with the 25 km limit; nothing in Explore warns while drawing. |
| Add a city on the 5 km town | ✓ | ✓ | ✓ | ✗ | Switch is on by default; offline failure only in the Extrude footer (U6). |
| **3 Set size and export an STL** | | | | | |
| Open Extrude | ✓ | ✓ | ✓ | ✓ | "Building mesh…" then the model. |
| Make it fit the printer | ✗ | ~ | ~ | ✓ | Needs "Fill bed", a small link; nothing says it does not fit (U1). |
| Choose STL | ✓ | ✓ | ✓ | ✓ | Button becomes "Download STL" once it fits. |
| Download | ✓ | ~ | ✓ | ✓ | Below the fold; toast "STL ready … watertight". |
| Check before printing | ~ | ~ | ✓ | ✓ | Collapsed bar under Download ([w06](ux-2026-12-31/w06-preflight.png)). |
| **4 Build and download a city print** | | | | | |
| Select the town, open Extrude | ✓ | ✓ | ✓ | ✓ | Layers card appears. |
| Understand what will print | ~ | ✓ | ~ | ✗ | Building heights card first; failure hidden in footer. |
| Download | ~ | ~ | ~ | – | Button "Download model + pieces (.zip)", 9 pieces by default (U1, U2). Not run offline. |

## Step 5: states inventory

Simulated with Playwright: failed = route answered 500; slow = 6 s CDP latency; offline =
`context.set_offline(True)` after load; empty = regions answered `[]`.

| Panel | Empty | Loading | Slow (> 5 s) | Failed | Offline |
|---|---|---|---|---|---|
| Explore region list | "Draw a region on the map to begin" + how ✓ | none | shows the *empty* text ✗ (U7) | "Could not load regions: HTTP 500 Internal Server Error", no retry ✗ | (page needs the server to load) |
| Edit canvas | "Select a region, then load terrain data" (also shown *with* a region ✗) | toast "Loading DEM data…" ✓ | blank canvas, no indicator for > 5 s ✗ | toast "Failed to load DEM: DEM provider error" ~ (no retry) | toast "Failed to load DEM: Failed to fetch" ✗ |
| Edit layer rows | "Not loaded yet", "Waiting for the terrain" ✓ | "computing…" on Final height ✓ | stays "Not loaded yet" ✗ | unchanged ✗ | unchanged ✗ |
| Extrude viewer | "Pick a region in Explore to see it in 3D" ✓ | "Building mesh…" ✓ | "Building mesh…" ✓ | "Mesh build failed — see the status line below" + toast ✓ | hourglass "Loading the terrain…" stays after the failure toast ✗ |
| Extrude panel | Size card with 0 mm values ✗ | values shown before the model | fine | unchanged | "Max size 0 mm", Printed size "—" ✗ |
| City model (town) | – | footer text | – | raw MAP2STL_OFFLINE text in footer ✗ (U6) | same |
| Header | – | "Saving…" ✓ | – | – | no offline indicator ✗ |

Screens: [s-explore-empty](ux-2026-12-31/s-explore-empty.png), [s-edit-noregion](ux-2026-12-31/s-edit-noregion.png),
[s-extrude-noregion](ux-2026-12-31/s-extrude-noregion.png), [s-explore-regions-failed](ux-2026-12-31/s-explore-regions-failed.png),
[s-explore-regions-slow](ux-2026-12-31/s-explore-regions-slow.png), [s-edit-dem-failed](ux-2026-12-31/s-edit-dem-failed.png),
[s-edit-dem-slow](ux-2026-12-31/s-edit-dem-slow.png), [s-extrude-failed](ux-2026-12-31/s-extrude-failed.png),
[s-extrude-slow](ux-2026-12-31/s-extrude-slow.png), [s-offline-load-dem](ux-2026-12-31/s-offline-load-dem.png),
[s-offline-extrude](ux-2026-12-31/s-offline-extrude.png).

## Step 6: keyboard-only and 200 % zoom

**Keyboard** (Tab from page load):

- Focus is visible on every stop (browser ring or a 2 px outline) ([kbd-focus-3](ux-2026-12-31/kbd-focus-3.png)). ✓
- Order: header (pill, tabs, Tools, ?) → region panel buttons → search → filters → regions →
  New region → map. ✓ logical.
- Each region costs two stops (row + ✎), so the map's place search is stop 64 with 17 regions. No
  skip link. Sev 2: add "Skip to map" or make ✎ reachable by arrow keys inside the row.
- Enter on a focused region row selects it. ✓
- Drawing a box is mouse-only (Leaflet draw); New region opens the editor where coordinates can
  be typed. Acceptable under the appendix's "desktop first".
- Extrude: 29 stops from the Extrude tab to Download (toast close buttons, viewer toggles first).
  The Max size, Height and Base sliders have **no accessible name** (`modelWidthSlider`,
  `modelHeightSlider`, `exportBaseHeight`). Sev 2: add `aria-label`s.
- The 3D view has no keyboard orbit; Reset view is reachable.

**200 % zoom** (650×410 CSS px at device scale 2): no page-level horizontal scroll in any tab.
Explore breaks (U8, [zoom200-explore](ux-2026-12-31/zoom200-explore.png)); Edit folds the layer
list to an icon strip, usable ([zoom200-edit](ux-2026-12-31/zoom200-edit.png)); Extrude keeps the
panel but the viewer's buttons overlap the readouts ([zoom200-extrude](ux-2026-12-31/zoom200-extrude.png)).

## What works (keep)

- "✓ Saved" / "Saving…" in the header; ticks on visited tabs.
- Layer rows say why a layer is unavailable and what the switch and eye mean.
- Earth Engine banner with "Set up".
- Extrude builds on its own, shows progress, and the STL export is fast with a watertight check.
- Region selection works from the keyboard.

## Feeds into

- Severity 3 items U1–U8 are in [docs/issues.md](../../issues.md) ("Active bugs — UX review").
- Regrouping and mockups: [settings-inventory-2026-12-31.md](settings-inventory-2026-12-31.md) §9.
