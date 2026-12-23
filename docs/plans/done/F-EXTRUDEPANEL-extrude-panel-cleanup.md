# F-EXTRUDEPANEL — Extrude panel cleanup

Status: done (2026-12-05). Asked for by the user on 2026-12-01 ("clean up the menu on the
right of the extrude"); the mockup `docs/mockups/extrude-panel-cleanup.png` was shown and
the user said to continue.

## Goal

The Extrude panel had four problems the user named: duplicated controls, too long with
everything open, a cluttered layers table, and poor order/grouping. Rebuild it as the mockup
shows, keeping every capability and every control id the ES modules read.

## Layout (top to bottom)

1. **Progress bar** — unchanged.
2. **Printed size** — the size, the scale line, and ONE fit line: green "Fits the … bed", or an
   amber badge "Bigger than the … bed" with links **Fit bed** and **Split C × R** (the second is
   hidden once Split is on; the badge then reads "Printed in C × R pieces").
3. **Size** (Reset link) — Printer, custom bed, Max size (number, Fill bed, slider), Height, Base.
4. **Pieces** — Split switch; when on: Grid (terrain: `#splitCols` × `#splitRows` with an Auto
   link; city: `#cityPieceMm` with the resulting C × R), Cut lines, **Joints ›** (drill-in:
   knob shape, width, depth, clearance, engrave ids, fit test, reset dragged cuts), Lay out on
   plates.
5. **Layers** (city regions only; Reset link) — one row per layer with a summary ("raised
   0.4 mm", "Off") and a chevron; tapping opens a drill-in with Mode (segmented, plus Off) and
   Amount. Buildings' drill-in also lists Fortifications, City walls, Towers, Churches.
6. **Download** — unchanged (format pills, button, Check before printing).
7. **More** — rows Vertical & surface, Engraving & contours, Cross-section, Model score, 3D view.
   Tapping one opens its section in place under the row; one open at a time; all closed at
   start. The open one is remembered (stores/uiMode.ts).

## Removed duplicates

- The second size warning (`mfit` plus the Split hint "Needed at this size", plus Puzzle
  details' own "needs 3×3 / Use" line): one badge in Printed size.
- The "More settings" switch list (`ToolSwitches.vue`) with the sections repeated under it.
- Puzzle details' Terrain/City puzzle checkboxes: the Split switch drives them (kept hidden).

## Rules

- Every control id stays in the DOM at all times (drill-ins and More sections use `v-show`).
  `export-handlers.js::_cityLayerSettings` queries `[id^="cityLayer_"]`, and
  `event-listeners-export.js` listens for input/change by id.
- A control changed by a button (segmented mode, Off) dispatches a bubbling `change` event on
  its real input so the module listeners fire.
- `#printDimensions` moves into Vertical & surface with its ids.

## Files

`app/client/static/js/vue/components/views/ModelContainer.vue`,
`app/client/static/js/vue/stores/uiMode.ts` (drop the `cityLayers` and `puzzle` tools; add
`openOnly`), `app/client/static/js/vue/components/shared/ToolSwitches.vue` (removed),
`tests/js/uiMode.test.js`.

## Success

- Build passes; vitest passes.
- In the browser on Breckenridge (city) and a terrain region: every id from the old panel is
  present once; download, split, joints, layers and More sections work; the build matches the
  mockup PNG.
