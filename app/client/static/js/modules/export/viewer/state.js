/**
 * viewer/state.js — the viewer's shared mutable state.
 *
 * Every `let` that more than one viewer module reads or writes is a field of the one object `V`
 * (an importer cannot reassign an imported `let`). The `const` registries below are shared as they are.
 */

export const _hiddenLayers = new Set();   // legend labels switched off in the Layers legend
// Gcode state: draw ranges per layer (extRanges: [start, end) in the shared extrude INDEX, so hidden
// line types can be left out; trvRanges: vertex ranges of the travel buffer), the shown layer
// (1-based), the travel switch, the bright/dim/travel objects and the fit box. `layers` keeps the
// parsed arrays so a new colouring only rewrites the colour attribute. colorBy and hidden (line
// types switched off) survive a new slice.
export const _gcode = { extRanges: [], trvRanges: [], layer: 0, travel: false, bright: null, dim: null,
                 trv: null, box: null, zs: [], layers: [], vBase: [], colAttr: null, idxAttr: null,
                 range: null, colorBy: 'type', hidden: new Set() };
// Pieces state: mesh per key, per-key switch, isolated key, selection, explode mm, axis signs.
export const _pieces = { meshes: new Map(), shown: new Map(), isolated: null, selected: null,
                  explodeMm: 0, signs: { colSign: 1, rowSign: 1 } };
// The background City Model build: its request key and layers, state ('idle' |
// 'scheduled' | 'running' | 'done' | 'error'), finished parts file, the preview
// status line its progress is appended to, and the display frame of its preview.
export const _full = { key: '', layers: {}, state: 'idle', buffer: null, timer: null, frame: null,
                status: '', run: null, taskId: null };
/** Shared mutable viewer fields (see the header). */
export const V = {
    modelScene: null,
    modelCamera: null,
    modelRenderer: null,
    terrainMesh: null,
    cityQuickMesh: null,  // buildings on the preview until the City Model replaces them
    cityFullGroup: null,  // the finished City Model's parts (city-fullmodel.js)
    piecesGroup: null,  // Pieces view: one mesh per printed piece (showPieces)
    _piecesMode: false,  // Pieces view on: draw piecesGroup instead of the model
    gcodeGroup: null,  // Print view: the sliced layers as line segments (showGcode)
    _gcodeMode: false,  // Print view on: draw gcodeGroup instead of the model and pieces
    // What a City model layer edit needs from the last good preview (refreshCityLayers):
    // the few fields of its data and its status line for a given quick-view count.
    _lastPreview: null,
    viewerAutoRotate: false,
    needsRender: true,
    _wireframeActive: false,  // Wireframe checkbox, applied to every displayed mesh
    // Latest mesh scale info, set by _buildMeshFromPreview, read by _updateSceneOverlays
    geometry_scale_for_overlays: { scale: 1, cols: 0, rows: 0, totalHeightMm: 0 },
    _hudMeshLines: [],  // mesh stats, from the last preview
    _hudBed: null,  // { text, fits } from updateBedOutline
    _hudGrid: '',  // ground-grid cell size, from _updateSceneOverlays
    _previewSeq: 0,
    _cutDrag: null,  // { axis: 'cols' | 'rows', index, grid } while a cut is dragged
    _raycaster: null,
};
