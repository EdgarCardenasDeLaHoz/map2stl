/**
 * modules/presets.js — Preset profiles and per-region settings persistence.
 *
 * Loaded as a plain <script> before app.js. All public functions are exposed
 * on window so app.js can call them directly.
 *
 * Public API (all on window):
 *   initPresetProfiles()                    — load localStorage presets + wire UI
 *   getCurrentSettings()                    — return partial settings snapshot
 *   collectAllSettings()                    — return full settings snapshot
 *   applyAllSettings(s)                     — restore full settings snapshot to form
 *   saveRegionSettings()                    — POST current settings for selected region
 *                                             (called by autosave; there is no Save button)
 *   loadAndApplyRegionSettings(regionName)  — GET + apply saved region settings
 *
 * External dependencies (accessed via window / window.appState):
 *   window.api                  — api.js module
 *   window.curvePresets         — curve preset key→points map (set by app.js)
 *   window.setCurvePreset(name) — apply a curve preset (set by app.js)
 *   window.loadAllLayers()      — trigger full layer reload (set by app.js)
 *   window.appState.selectedRegion
 *   window.appState.activeCurvePreset
 *   window.appState.curvePoints
 *   window.appState._applyCurveSettings(points, presetName)
 *   window.showToast(msg, type)        — global from app.js file-top
 */

import { cutsForSave, normalizeCuts } from '../export/cut-state.js';
import { GRID_PRESET_FIELDS, GRID_DEFAULTS } from '../dem/grid-options.js';
import { storedRotation } from '../layers/view-rotation.js';
import { selectedDemSource } from '../dem/dem-source.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { applyLayerStackState, getLayerStackState } from '../layers/stacked-layers.js';
import { refreshTrailsCategories } from '../layers/trails-overlay.js';
import { drawRiverLines } from '../layers/river-lines.js';
import { setViewRotation } from '../layers/view-rotation.js';

// ─────────────────────────────────────────────────────────────────────────────
// State
// ─────────────────────────────────────────────────────────────────────────────

const PRESET_VERSION = 1;

const builtInPresets = {
    'default': {
        dim: 200, depthScale: 0.5, waterScale: 0.05,
        colormap: 'terrain', subtractWater: true, satScale: 500, elevationCurve: 'linear'
    },
    'high-detail': {
        dim: 600, depthScale: 0.3, waterScale: 0.03,
        colormap: 'terrain', subtractWater: true, satScale: 250, elevationCurve: 'linear'
    },
    'print-ready': {
        dim: 400, depthScale: 0.8, waterScale: 0.1,
        colormap: 'gray', subtractWater: true, satScale: 500, elevationCurve: 's-curve'
    },
    'mountain': {
        dim: 400, depthScale: 0.2, waterScale: 0.02,
        colormap: 'terrain', subtractWater: true, satScale: 500, elevationCurve: 'enhance-peaks'
    },
    'coastal': {
        dim: 600, depthScale: 0.7, waterScale: 0.15,
        colormap: 'viridis', subtractWater: true, satScale: 300, elevationCurve: 'compress-depths'
    }
};

let _userPresets = {};
let _loadGen = 0;
// The collectAllSettings() snapshot taken before the last preset load (revert).
let _presetSnapshot = null;

// ─────────────────────────────────────────────────────────────────────────────
// Init
// ─────────────────────────────────────────────────────────────────────────────

function initPresetProfiles() {
    let saved = null;
    try { saved = localStorage.getItem('map2stl_userPresets'); } catch (_) { /* best-effort; failure is non-fatal */ }
    if (saved) {
        try {
            const raw = JSON.parse(saved);
            _userPresets = {};
            for (const [name, preset] of Object.entries(raw)) {
                _userPresets[name] = _migratePreset(preset);
            }
        } catch (e) {
            console.warn('Failed to load user presets:', e);
        }
    }
    updatePresetSelect();
    _setupPresetEventListeners();
    setupAutoSave();
}

function _setupPresetEventListeners() {
    const loadBtn = document.getElementById('loadPresetBtn');
    const saveBtn = document.getElementById('savePresetBtn');
    const deleteBtn = document.getElementById('deletePresetBtn');
    const revertBtn = document.getElementById('revertPresetBtn');
    const confirmBtn = document.getElementById('confirmSavePresetBtn');
    const cancelBtn = document.getElementById('cancelSavePresetBtn');
    const presetSelect = document.getElementById('presetSelect');

    if (loadBtn) loadBtn.addEventListener('click', loadSelectedPreset);
    if (saveBtn) saveBtn.addEventListener('click', showSavePresetDialog);
    if (deleteBtn) deleteBtn.addEventListener('click', deleteSelectedPreset);
    if (revertBtn) revertBtn.addEventListener('click', revertPreset);
    if (confirmBtn) confirmBtn.addEventListener('click', saveNewPreset);
    if (cancelBtn) cancelBtn.addEventListener('click', hideSavePresetDialog);
    if (presetSelect) presetSelect.addEventListener('dblclick', loadSelectedPreset);
}

// ─────────────────────────────────────────────────────────────────────────────
// Preset select
// ─────────────────────────────────────────────────────────────────────────────

function updatePresetSelect() {
    const select = document.getElementById('presetSelect');
    if (!select) return;

    select.innerHTML = '<option value="">-- Select Preset --</option>';

    const view = document.createElement('optgroup');
    view.label = 'View';
    Object.keys(builtInPresets).forEach(name => {
        const option = document.createElement('option');
        option.value = name;
        option.textContent = name.split('-').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
        view.appendChild(option);
    });
    select.appendChild(view);

    if (Object.keys(_userPresets).length > 0) {
        const optgroup = document.createElement('optgroup');
        optgroup.label = '📁 My Presets';
        Object.keys(_userPresets).forEach(name => {
            const option = document.createElement('option');
            option.value = 'user:' + name;
            option.textContent = name;
            optgroup.appendChild(option);
        });
        select.appendChild(optgroup);
    }
}

function loadSelectedPreset() {
    const select = document.getElementById('presetSelect');
    if (!select || !select.value) { showToast('Select a preset first', 'warning'); return; }

    const preset = select.value.startsWith('user:')
        ? _userPresets[select.value.substring(5)]
        : builtInPresets[select.value];

    if (!preset) { showToast('Preset not found', 'error'); return; }

    // Snapshot current settings so the user can revert
    _presetSnapshot = collectAllSettings();
    const revertBtn = document.getElementById('revertPresetBtn');
    if (revertBtn) revertBtn.style.display = '';

    applyPreset(preset);
    // applyPreset writes values without events: save them like a user edit.
    _scheduleAutoSave();
    showToast('Preset loaded!', 'success');
}

/**
 * Revert to the settings snapshot taken before the last preset load.
 * Exposed on window so external callers (buttons, console) can trigger it.
 */
function revertPreset() {
    if (!_presetSnapshot) { showToast('Nothing to revert', 'info'); return; }
    applyAllSettings(_presetSnapshot);
    _scheduleAutoSave();
    _presetSnapshot = null;
    const revertBtn = document.getElementById('revertPresetBtn');
    if (revertBtn) revertBtn.style.display = 'none';
    showToast('Preset reverted', 'info');
}

/**
 * Migrate an older user preset to the current schema, filling in missing
 * keys with built-in defaults. Adds a `_version` field to the stored object.
 * @param {Object} preset
 * @returns {Object}
 */
function _migratePreset(preset) {
    if (!preset || typeof preset !== 'object') return preset;
    const defaults = builtInPresets['default'];
    const migrated = Object.assign({}, defaults, preset, { _version: PRESET_VERSION });
    return migrated;
}

// ─────────────────────────────────────────────────────────────────────────────
// Apply / collect settings
// ─────────────────────────────────────────────────────────────────────────────

// Reusable form field accessors — shared by applyPreset, getCurrentSettings,
// collectAllSettings, and applyAllSettings.
const _get = id => document.getElementById(id);
const _flt = (id, def) => { const v = parseFloat(_get(id)?.value); return isNaN(v) ? def : v; };
const _int = (id, def) => { const v = parseInt(_get(id)?.value); return isNaN(v) ? def : v; };
const _chk = (id, def) => _get(id) ? _get(id).checked : def;
const _str = (id, def) => _get(id)?.value || def;
// Defaults come from the server (GET /api/settings/default, kept in appState.defaults);
// the client carries no copy. Before the first load they are undefined.
const _warnedDv = new Set();
const _dv = (path) => {
    const v = path.split('.').reduce((o, k) => o?.[k], window.appState?.defaults);
    if (v === undefined && !_warnedDv.has(path)) {
        _warnedDv.add(path);
        console.warn(`Server default missing for "${path}" (appState.defaults not loaded?)`);
    }
    return v;
};

/** Fetch the region-less server defaults once at startup into appState.defaults. */
async function loadServerDefaults() {
    if (window.appState?.defaults) return;
    const { data, error } = await api.settings.default();
    if (!error && data?.settings && !window.appState.defaults) window.appState.defaults = data.settings;
}
const _set = (id, val) => { const el = _get(id); if (el && val != null) el.value = val; };
const _setChk = (id, val) => { const el = _get(id); if (el && val != null) el.checked = Boolean(val); };

function applyPreset(preset) {
    const set = _set;
    const setChk = _setChk;
    if (preset.dim) set('paramDim', preset.dim);
    if (preset.colormap) set('demColormap', preset.colormap);
    if (preset.satScale !== undefined) {
        set('waterResolution', preset.satScale);
        window.appState.demParams.satScale = preset.satScale;
    }
    if (preset.depthScale !== undefined) {
        set('paramDepthScale', preset.depthScale);
        window.appState.demParams.depthScale = preset.depthScale;
    }
    if (preset.waterScale !== undefined) {
        set('paramWaterScale', preset.waterScale);
        window.appState.demParams.waterScale = preset.waterScale;
    }
    if (preset.subtractWater !== undefined) {
        setChk('paramSubtractWater', preset.subtractWater);
        window.appState.demParams.subtractWater = preset.subtractWater;
    }

    if (preset.elevationCurve && window.curvePresets?.[preset.elevationCurve]) {
        window.setCurvePreset?.(preset.elevationCurve);
        document.querySelectorAll('.curve-presets button').forEach(b => {
            b.classList.toggle('active', b.dataset.preset === preset.elevationCurve);
        });
    }

    if (document.getElementById('autoReloadLayers')?.checked && window.appState.selectedRegion) {
        window.loadAllLayers?.();
    }
}

/**
 * Return a partial settings object for the preset save dialog.
 * @returns {{dim, depthScale, waterScale, colormap, subtractWater, satScale, elevationCurve}}
 */
function getCurrentSettings() {
    return {
        dim: _int('paramDim', _dv('dem.dim')),
        depthScale: _flt('paramDepthScale', _dv('dem.depth_scale')),
        waterScale: _flt('paramWaterScale', _dv('dem.water_scale')),
        colormap: _str('demColormap', _dv('view.colormap')),
        subtractWater: _chk('paramSubtractWater', _dv('dem.subtract_water')),
        satScale: _int('waterResolution', _dv('water.dim')),
        elevationCurve: window.appState.activeCurvePreset || 'linear',
    };
}

/**
 * Collect all editable settings into a grouped object that mirrors
 * terrain_session.py's _DEFAULT_SETTINGS structure exactly.
 * @returns {Object}
 */
function collectAllSettings() {
    // city.layers from individual checkboxes
    const cityLayers = [];
    if (_chk('cityLayerBuildings', true)) cityLayers.push('buildings');
    if (_chk('cityLayerRoads', true)) cityLayers.push('roads');
    if (_chk('cityLayerWaterways', true)) cityLayers.push('waterways');

    const rescaleMin = _get('rescaleMin')?.value;
    const rescaleMax = _get('rescaleMax')?.value;
    return {
        // F-CUT: the region's named cuts. Always written: the settings blob is replaced wholesale.
        cuts: cutsForSave(),
        dem: {
            dim: _int('paramDim', _dv('dem.dim')),
            depth_scale: _flt('paramDepthScale', _dv('dem.depth_scale')),
            water_scale: _flt('paramWaterScale', _dv('dem.water_scale')),
            subtract_water: _chk('paramSubtractWater', _dv('dem.subtract_water')),
            dem_source: selectedDemSource(),
            show_sat: false,
        },
        projection: {
            projection: _str('paramProjection', _dv('projection.projection')),
            clip_valid_region: _chk('paramClipNans', _dv('projection.clip_valid_region')),
        },
        view: {
            colormap: _str('demColormap', _dv('view.colormap')),
            rescale_min: rescaleMin && rescaleMin !== '' ? parseFloat(rescaleMin) : null,
            rescale_max: rescaleMax && rescaleMax !== '' ? parseFloat(rescaleMax) : null,
            gridlines_show: _chk('showGridlines', _dv('view.gridlines_show')),
            gridlines_count: _int('gridlineCount', _dv('view.gridlines_count')),
            // Every grid starts on (2026-10-14); a region saved with one off keeps it off.
            pixel_grid_show: _chk('showPixelGrid', _dv('view.pixel_grid_show')),
            real_grid_show: _chk('showRealGrid', _dv('view.real_grid_show')),
            // Spacing, units, colours and opacities of the three grids (dem/grid-options.js).
            ...Object.fromEntries(Object.entries(GRID_PRESET_FIELDS).map(([id, key]) => [key, _get(id)?.value ?? null])),
            // River lines on the Edit map (river-lines.js), view only; off by default.
            river_lines: _chk('hydroShowLines', _dv('view.river_lines')),
            elevation_curve: window.appState.activeCurvePreset || null,
            elevation_curve_points: (window.appState.curvePoints || []).map(pt => [pt.x, pt.y]),
            elevation_curve_vmin: window.appState.curveDataVmin ?? null,
            elevation_curve_vmax: window.appState.curveDataVmax ?? null,
            // The Layers rail's order, opacity and map-only visibility (stacked-layers.js).
            layers: getLayerStackState() ?? null,
            // The Edit map's view angle (display only; the model stays north-up).
            rotation: Number(window.appState.viewRotation) || 0,
        },
        water: {
            dim: _int('waterResolution', _dv('water.dim')),
            dataset: _str('waterDataset', _dv('water.dataset')),
        },
        esa: {
            dim: _int('esaResolution', _dv('esa.dim')),
            refine: _chk('esaRefine', _dv('esa.refine')),
        },
        satellite: {
            dim: _int('satImgResolution', _dv('satellite.dim')),
        },
        export: {
            model_height: _flt('exportModelHeight', _dv('export.model_height')),
            mm_per_pixel: _flt('mmPerPixel', _dv('export.mm_per_pixel')),
            base_height: _flt('exportBaseHeight', _dv('export.base_height')),
            exaggeration: _flt('exportExaggeration', _dv('export.exaggeration')),
            sea_level_cap: _chk('exportSeaLevelCap', _dv('export.sea_level_cap')),
            floor_val: _flt('exportFloorVal', _dv('export.floor_val')),
            engrave_label: _chk('exportEngraveLabel', _dv('export.engrave_label')),
            label_text: _str('exportLabelText', _dv('export.label_text')),
            contours: _chk('exportContours', _dv('export.contours')),
            contour_interval: _flt('exportContourInterval', _dv('export.contour_interval')),
            contour_style: _str('exportContourStyle', _dv('export.contour_style')),
            puzzle_z: null,
        },
        split: {
            split_rows: _int('splitRows', _dv('split.split_rows')),
            split_cols: _int('splitCols', _dv('split.split_cols')),
            knob_width_mm: _flt('splitKnobWidth', _dv('split.knob_width_mm')),
            knob_depth_mm: _flt('splitKnobDepth', _dv('split.knob_depth_mm')),
            clearance_mm: _flt('splitClearance', _dv('split.clearance_mm')),
            corner_radius_mm: _flt('splitCornerRadius', _dv('split.corner_radius_mm')),
            knob_shape: _str('splitKnobShape', _dv('split.knob_shape')),
            tabs_per_edge: _int('splitTabsPerEdge', 2),
            chamfer_mm: _flt('splitChamfer', _dv('split.chamfer_mm')),
        },
        city: {
            layers: cityLayers.length ? cityLayers : ['buildings', 'roads', 'waterways'],
            simplify_tolerance: _flt('citySimplifyTolerance', _dv('city.simplify_tolerance')),
            min_area: _flt('cityMinArea', _dv('city.min_area')),
            building_scale: _flt('cityLayer_buildings_value', _dv('city.building_scale')),
            road_depression_m: _flt('cityRoadDepression', _dv('city.road_depression_m')),
            water_depression_m: _flt('cityWaterOffset', _dv('city.water_depression_m')),
            roof_shapes: _str('cityRoofShapes', _dv('city.roof_shapes')),
            trees: _chk('cityTrees', true),
            level_ground: _chk('cityLevelGround', true),
            reference_landmarks: _chk('cityAlhambra', _dv('city.reference_landmarks')),
            simplify_terrain: true,
            // The Trails row of the Layers card: Off / Raised / Cut in, and the amount (mm).
            trails_layer: _get('cityLayer_trails_mode') ? {
                enabled: _chk('cityLayer_trails_enabled', _dv('city.enabled')),
                mode: _str('cityLayer_trails_mode', _dv('city.mode')),
                value: _flt('cityLayer_trails_value', _dv('city.value')),
            } : null,
            // The Built-up row: Auto (the server decides by scale), Raised or Off, and the amount (mm).
            builtup_layer: _get('cityLayer_builtup_mode') ? {
                auto: _get('cityLayer_builtup_enabled')?.dataset?.auto === '1',
                enabled: _chk('cityLayer_builtup_enabled', _dv('city.enabled')),
                value: _flt('cityLayer_builtup_value', _dv('city.value')),
            } : null,
        },
        hydrology: {
            // River source of truth for the preview and the Composite carve.
            // width_scale (x width from discharge) replaced width_factor,
            // whose old values meant a different width model; the preview's
            // own dim / depression / exponent are gone (it uses the DEM grid).
            source: _str('hydroSource', _dv('hydrology.source')),
            min_order: _int('hydroMinOrder', _dv('hydrology.min_order')),
            width_scale: _flt('hydroWidthFactor', _dv('hydrology.width_scale')),
        },
        // The terrain carve (Edit → Rivers & lakes, Composite & imports tool). Saved per region
        // since 2026-10-02: the live composite puts it in every preview and export, so it must
        // come back with the region, not reset to the page defaults on reload.
        composite: {
            enabled: _chk('compositeEnabled', false),
            water: _chk('compositeWaterEnabled', false),
            rivers: _chk('compositeRiversEnabled', false),
            lakes: _chk('compositeLakesEnabled', false),
            river_depth_scale: _flt('compositeRiverDepthScale', 1.0),
            river_depth_mm: _flt('compositeRiverDepthMm', 0.5),
            vector_rivers: _str('compositeVectorRivers', 'auto'),
            vector_rivers_min_depth_mm: _flt('compositeVectorRiversMinDepthMm', 0.1),
            lake_depth_m: _flt('compositeLakeDepth', 2.0),
            lake_min_area_ha: _flt('compositeLakeMinAreaHa', 1.0),
        },
        trails: {
            source: _str('trailsSource', 'all'),
            dim: _int('trailsDim', _dv('dem.dim')),
            relief_m: _flt('trailsReliefM', -2.0),
            width_m: _flt('trailsWidthM', 8.0),
            // Display-only from here down: these controls live in the Trails
            // Display view section and repaint the retained payload, but they
            // are saved with the fetch parameters so one preset restores the
            // whole layer.
            show_ski: _chk('trailsShowSki', true),
            show_hiking: _chk('trailsShowHiking', true),
            show_areas: _chk('trailsShowAreas', true),
            color_by_difficulty: _chk('trailsColorByDifficulty', false),
            ski_color: _str('trailsSkiColor', '#28bee6'),
            hiking_color: _str('trailsHikingColor', '#eb8228'),
        },
    };
}

/**
 * Apply a grouped settings object (same structure as collectAllSettings) back
 * to all form controls and appState. Accepts both grouped and legacy flat shapes.
 * @param {Object} s
 */
/** Carve settings of a region with none saved: off. Matches the page defaults. */
const COMPOSITE_DEFAULTS = Object.freeze({
    enabled: false, water: false, rivers: false, lakes: false,
    river_depth_scale: 1.0, lake_depth_m: 2.0, lake_min_area_ha: 1.0,
    vector_rivers: 'auto', vector_rivers_min_depth_mm: 0.1,
});

function _applyComposite(c) {
    const fire = (el) => el?.dispatchEvent(new Event('change', { bubbles: true }));
    const checks = { compositeWaterEnabled: c.water, compositeRiversEnabled: c.rivers,
        compositeLakesEnabled: c.lakes, compositeEnabled: c.enabled };
    const values = { compositeRiverDepthScale: c.river_depth_scale, compositeRiverDepthMm: c.river_depth_mm,
        compositeLakeDepth: c.lake_depth_m,
        compositeLakeMinAreaHa: c.lake_min_area_ha,
        compositeVectorRivers: c.vector_rivers,
        compositeVectorRiversMinDepthMm: c.vector_rivers_min_depth_mm };
    for (const [id, v] of Object.entries(values)) {
        const el = _get(id);
        if (el && v != null && String(el.value) !== String(v)) { el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); fire(el); }
    }
    // Channels first, the master switch last, so one recompute sees the final set.
    for (const [id, v] of Object.entries(checks)) {
        const el = _get(id);
        if (el && v != null && el.checked !== Boolean(v)) { el.checked = Boolean(v); fire(el); }
    }
}

/**
 * "Building height" slider (#cityLayer_buildings_value): regions saved before it became a multiplier hold 0.5, the old default
 * (mm per metre), not a choice. Read that as ×1.
 */
function _legacyBuildingScale(v) {
    return Number(v) === 0.5 ? 1.0 : v;
}

function applyAllSettings(s) {
    if (!s) return;
    const set = _set;
    const setChk = _setChk;

    // Support both grouped (new) and flat (legacy preset) shapes
    const dem = s.dem || s;
    const proj = s.projection || {};
    const view = s.view || s;
    const wat = s.water || s;
    const exp = s.export || s;
    const spl = s.split || {};
    const city = s.city || {};

    // F-CUT: only a full region snapshot carries `cuts`; presets and flat settings leave them alone.
    // The 3D preview is rebuilt by the DEM load / Extrude entry that follows, so no rebuild here.
    if (s.cuts && typeof s.cuts === 'object') window.appState.cuts = normalizeCuts(s.cuts);

    // dem group — new IDs: paramDepthScale, paramWaterScale, paramSubtractWater
    if (dem.dim != null) set('paramDim', dem.dim);
    if (dem.depth_scale != null) set('paramDepthScale', dem.depth_scale);
    if (dem.water_scale != null) set('paramWaterScale', dem.water_scale);
    if (dem.subtract_water != null) setChk('paramSubtractWater', dem.subtract_water);
    // Saved settings outlive the data behind them: a region stored months ago
    // can name a source whose tiles or API key are gone. Restoring it anyway
    // pins the select to an unavailable option (disabled blocks the user, not
    // an assignment) and every fetch comes back flat, so fall back to a source
    // that still works.
    if (dem.dem_source != null) {
        const sel = _get('paramDemSource');
        // Tells populateDemSources() the value is a real choice, not the markup default.
        if (sel) sel.dataset.demSourceChosen = '1';
        const wanted = sel?.querySelector(`option[value="${CSS.escape(String(dem.dem_source))}"]`);
        if (sel && wanted?.disabled) {
            const usable = sel.querySelector('option:not(:disabled)');
            if (usable) {
                console.warn(
                    `Saved DEM source "${dem.dem_source}" is unavailable (${wanted.title || 'no data'}); using "${usable.value}".`);
                sel.value = usable.value;
            }
        } else {
            set('paramDemSource', dem.dem_source);
        }
    }

    // projection group — new: paramMaintainDimensions
    const projVal = proj.projection ?? s.projection;
    if (projVal != null) {
        set('paramProjection', projVal);
        const projDesc = document.getElementById('projectionDescription');
        if (projDesc) {
            const descs = {
                'none': 'No correction — raw lat/lon grid displayed as-is.',
                'cosine': 'Horizontal scaling by cos(latitude). Corrects east-west distances.',
                'mercator': 'Web Mercator — vertical stretching increases towards poles.',
                'lambert': 'Lambert Cylindrical Equal-Area — preserves area at the cost of shape.',
                'sinusoidal': 'Sinusoidal — each row scaled by cos(lat), centred on meridian.',
                'laea': 'Lambert azimuthal equal-area — preserves area, centred on the region.',
                'lcc': 'Lambert conic conformal — preserves local shapes.',
            };
            projDesc.textContent = descs[projVal] || '';
        }
    }
    if (proj.clip_valid_region != null) setChk('paramClipNans', proj.clip_valid_region);

    // view group — gridlines now use #showGridlines (VisualizationSection)
    if (view.colormap != null) set('demColormap', view.colormap);
    // null or absent clears the field: the previous region's range must not carry over.
    for (const [id, v] of [['rescaleMin', view.rescale_min], ['rescaleMax', view.rescale_max]]) {
        const el = _get(id);
        if (el) el.value = v != null ? v : '';
    }
    if (view.gridlines_show != null) setChk('showGridlines', view.gridlines_show);
    if (view.gridlines_count != null) set('gridlineCount', view.gridlines_count);
    // Regions saved before these were kept get the default (on), not the last region's choice.
    setChk('showPixelGrid', view.pixel_grid_show ?? true);
    setChk('showRealGrid', view.real_grid_show ?? true);
    // Old regions lack these keys: put each control back to its default rather than keep the last region's.
    {
        const gridDefaults = {
            gridUnitMode: 'auto', gridMetersSpacing: String(GRID_DEFAULTS.kmPreset), gridSpacingValue: String(GRID_DEFAULTS.customSpacing),
            gridLineColor: GRID_DEFAULTS.straightColor, gridLineOpacity: String(GRID_DEFAULTS.straightOpacity),
            realGridMode: 'auto', realGridSpacing: String(GRID_DEFAULTS.customSpacing),
            realGridColor: GRID_DEFAULTS.realColor, realGridOpacity: String(GRID_DEFAULTS.realOpacity),
            pixelGridSpacing: String(GRID_DEFAULTS.pixelSpacing), pixelGridColor: GRID_DEFAULTS.pixelColor,
            pixelGridOpacity: String(GRID_DEFAULTS.pixelOpacity),
        };
        for (const [id, key] of Object.entries(GRID_PRESET_FIELDS)) {
            let v = view[key] ?? gridDefaults[id];
            if (id === 'gridUnitMode' && v === 'meters') v = 'km';
            set(id, v);
        }
        window.syncGridSpacingRows?.();
    }
    setChk('hydroShowLines', view.river_lines ?? false);
    drawRiverLines();
    // null (a region saved before the rail owned it) puts the default order back.
    if (s.view && 'layers' in view) applyLayerStackState(view.layers);
    // The region's saved view angle: turns the map and the compass (display only).
    const savedRotation = storedRotation(s);
    if (savedRotation != null) setViewRotation(savedRotation);
    if (view.elevation_curve_points && Array.isArray(view.elevation_curve_points) && view.elevation_curve_points.length >= 2) {
        const points = view.elevation_curve_points.map(pt => ({ x: pt[0], y: pt[1] }));
        // If the saved curve was created with a different elevation range,
        // rescale points so absolute elevation anchors are preserved.
        const savedVmin = view.elevation_curve_vmin;
        const savedVmax = view.elevation_curve_vmax;
        const curVmin = window.appState.curveDataVmin;
        const curVmax = window.appState.curveDataVmax;
        if (savedVmin != null && savedVmax != null && curVmin != null && curVmax != null
            && (savedVmin !== curVmin || savedVmax !== curVmax)) {
            const oldRange = savedVmax - savedVmin;
            const newRange = curVmax - curVmin;
            if (oldRange && newRange) {
                for (const pt of points) {
                    const absElev = pt.x * oldRange + savedVmin;
                    pt.x = Math.max(0, Math.min(1, (absElev - curVmin) / newRange));
                }
            }
        }
        window.appState._applyCurveSettings?.(points, view.elevation_curve || 'custom');
    }

    // water group
    const waterDimVal = wat.dim ?? wat.sat_scale ?? s.dim ?? s.sat_scale;
    if (waterDimVal != null) set('waterResolution', waterDimVal);
    if (wat.dataset != null) set('waterDataset', wat.dataset);

    // satellite group — image resolution
    const sat = s.satellite || {};
    if (sat.dim != null) set('satImgResolution', sat.dim);

    // esa group — independent ESA land cover resolution
    const esa = s.esa || {};
    const esaDimVal = esa.dim ?? esa.sat_scale;
    if (esaDimVal != null) set('esaResolution', esaDimVal);
    // On unless the region saved it off (regions saved before 2026-12-12 get it on).
    _setChk('esaRefine', esa.refine ?? true);

    // export group — new IDs: exportModelHeight, exportBaseHeight, exportExaggeration, etc.
    if (exp.model_height != null) set('exportModelHeight', exp.model_height);
    // Always set: a region saved before mm/px was saved starts at 1 mm per pixel, not
    // at the previous region's value.
    set('mmPerPixel', exp.mm_per_pixel ?? 1.0);
    if (exp.base_height != null) set('exportBaseHeight', exp.base_height);
    if (exp.exaggeration != null) set('exportExaggeration', exp.exaggeration);
    if (exp.sea_level_cap != null) setChk('exportSeaLevelCap', exp.sea_level_cap);
    if (exp.floor_val != null) set('exportFloorVal', exp.floor_val);
    if (exp.engrave_label != null) setChk('exportEngraveLabel', exp.engrave_label);
    if (exp.label_text != null) set('exportLabelText', exp.label_text);
    if (exp.contours != null) setChk('exportContours', exp.contours);
    if (exp.contour_interval != null) set('exportContourInterval', exp.contour_interval);
    if (exp.contour_style != null) set('exportContourStyle', exp.contour_style);

    // split group — splitRows, splitCols and the jigsaw knob/clearance fields.
    if (spl.split_rows != null) set('splitRows', spl.split_rows);
    if (spl.split_cols != null) set('splitCols', spl.split_cols);
    // 0 is saved for a blank (automatic) knob size: show it blank, as the 'Auto' placeholder.
    if (spl.knob_width_mm != null) set('splitKnobWidth', spl.knob_width_mm || '');
    if (spl.knob_depth_mm != null) set('splitKnobDepth', spl.knob_depth_mm || '');
    if (spl.clearance_mm != null) set('splitClearance', spl.clearance_mm);
    if (spl.corner_radius_mm != null) set('splitCornerRadius', spl.corner_radius_mm);
    if (spl.knob_shape != null) set('splitKnobShape', spl.knob_shape);
    if (spl.tabs_per_edge != null) set('splitTabsPerEdge', spl.tabs_per_edge);
    if (spl.chamfer_mm != null) set('splitChamfer', spl.chamfer_mm);

    // city group — road_depression_m → #cityRoadDepression
    if (city.simplify_tolerance != null) set('citySimplifyTolerance', city.simplify_tolerance);
    if (city.min_area != null) set('cityMinArea', city.min_area);
    if (city.building_scale != null) {
        set('cityLayer_buildings_value', _legacyBuildingScale(city.building_scale));
        // ModelContainer.vue binds it with v-model.number: without an input event Vue puts the old value back.
        _get('cityLayer_buildings_value')?.dispatchEvent(new Event('input', { bubbles: true }));
    }
    if (city.road_depression_m != null) set('cityRoadDepression', city.road_depression_m);
    if (city.water_depression_m != null) set('cityWaterOffset', city.water_depression_m);
    if (city.roof_shapes != null) set('cityRoofShapes', city.roof_shapes === 'off' ? 'off' : 'auto');
    if (city.trails_layer && typeof city.trails_layer === 'object') {
        window.setCityLayer?.('trails', city.trails_layer);
    }
    if (city.builtup_layer && typeof city.builtup_layer === 'object') {
        window.setCityLayer?.('builtup', city.builtup_layer);
    }
    if (typeof city.trees === 'boolean') setChk('cityTrees', city.trees);
    if (typeof city.level_ground === 'boolean') setChk('cityLevelGround', city.level_ground);
    if (typeof city.reference_landmarks === 'boolean') setChk('cityAlhambra', city.reference_landmarks);
    if (Array.isArray(city.layers)) {
        setChk('cityLayerBuildings', city.layers.includes('buildings'));
        setChk('cityLayerRoads', city.layers.includes('roads'));
        setChk('cityLayerWaterways', city.layers.includes('waterways'));
    }

    // hydrology group
    const hydro = s.hydrology || {};
    if (hydro.source != null) set('hydroSource', hydro.source);
    if (hydro.min_order != null) set('hydroMinOrder', hydro.min_order);
    // Legacy dim / depression_m / order_exponent / width_factor are ignored.
    if (hydro.width_scale != null) set('hydroWidthFactor', hydro.width_scale);

    // composite group — a region saved before 2026-10-02 has none: nothing carved, as its
    // exports had without Apply. Change events let composite-dem.js pick the values up.
    _applyComposite({ ...COMPOSITE_DEFAULTS, ...(s.composite || {}) });

    // trails group
    const trails = s.trails || {};
    if (trails.source != null) set('trailsSource', trails.source);
    if (trails.dim != null) set('trailsDim', trails.dim);
    else if (dem.dim != null) set('trailsDim', dem.dim);
    if (trails.relief_m != null) set('trailsReliefM', trails.relief_m);
    if (trails.width_m != null) set('trailsWidthM', trails.width_m);
    if (trails.show_ski != null) setChk('trailsShowSki', !!trails.show_ski);
    if (trails.show_hiking != null) setChk('trailsShowHiking', !!trails.show_hiking);
    if (trails.show_areas != null) setChk('trailsShowAreas', !!trails.show_areas);
    if (trails.color_by_difficulty != null) {
        setChk('trailsColorByDifficulty', !!trails.color_by_difficulty);
    }
    if (trails.ski_color != null) set('trailsSkiColor', trails.ski_color);
    if (trails.hiking_color != null) set('trailsHikingColor', trails.hiking_color);
    // A preset that changes how trails look must show it without a refetch.
    refreshTrailsCategories();
}

// ─────────────────────────────────────────────────────────────────────────────
// Region settings persistence
// ─────────────────────────────────────────────────────────────────────────────

/**
 * POST the current settings for *regionName* (default: the selected region).
 * Autosave calls this; the header status says "✓ Saved" or why it did not.
 * @returns {Promise<boolean>} true when saved
 */
async function saveRegionSettings(regionName) {
    const name = regionName || window.appState.selectedRegion?.name;
    if (!name) return false;
    _setStatus('pending', 'Saving…');
    // Snapshot now, send in order: a later save can never be overtaken by an earlier one.
    const settings = collectAllSettings();
    let error;
    const run = _saveChain.then(() => api.regions.saveSettings(name, settings));
    _saveChain = run.catch(() => {});
    try {
        ({ error } = await run);
    } catch (e) {
        error = e.message;
    }
    if (error) {
        _setStatus('failed', '⚠ Not saved');
        throw new Error(error);
    }
    _setDirty(false);
    _setStatus('saved', '✓ Saved');
    return true;
}

function _mergeSettings(base, overlay) {
    const result = Array.isArray(base) ? [...base] : { ...(base || {}) };
    if (!overlay || typeof overlay !== 'object') return result;
    for (const [key, value] of Object.entries(overlay)) {
        if (value && typeof value === 'object' && !Array.isArray(value)) {
            result[key] = _mergeSettings(result[key], value);
        } else {
            result[key] = value;
        }
    }
    return result;
}

/** True when a settings GET error means "nothing saved" (the region has no row), not a failure. */
function _isNoneSaved(error) {
    return /\b404\b|not found/i.test(String(error));
}

/**
 * GET + apply the saved settings of *regionName*.
 * @returns {Promise<boolean|null>} true: saved settings applied; false: none saved (defaults)
 *   or the load failed (autosave blocked for the region); null: the response was stale
 *   (another region was selected meanwhile) and nothing was applied.
 */
async function loadAndApplyRegionSettings(regionName) {
    const gen = ++_loadGen;
    const isStale = () => gen !== _loadGen || window.appState?.selectedRegion?.name !== regionName;
    try {
        const [{ data: defaultsData, error: defaultsError }, { data, error }] = await Promise.all([
            api.settings.default(window.appState?.selectedRegion),
            api.regions.getSettings(regionName),
        ]);
        if (isStale()) return null;
        const failed = !!error && !_isNoneSaved(error);
        if (failed) _blockAutoSave(regionName); else _blockedRegions.delete(regionName);
        const defaults = !defaultsError && defaultsData?.settings ? defaultsData.settings : null;
        if (defaults) window.appState.defaults = defaults;
        if (!error && data) {
            const saved = data.settings || {};
            const merged = defaults ? _mergeSettings(defaults, saved) : saved;
            // No saved layer stack: reset it rather than keep the previous region's.
            if (merged.view && !merged.view.layers) merged.view = { ...merged.view, layers: null };
            _applyStored(merged);
            return true;
        }
        if (defaults) {
            applyLayerStackState(null);
            _applyStored(defaults);
            return false;
        }
    } catch (_) {
        // Network error: the saved settings are unknown, so nothing may overwrite them.
        if (!isStale()) _blockAutoSave(regionName);
        else return null;
    }
    return false;
}

// ─────────────────────────────────────────────────────────────────────────────
// Preset save / delete dialog
// ─────────────────────────────────────────────────────────────────────────────

function showSavePresetDialog() {
    const dialog = document.getElementById('presetSaveDialog');
    const input = document.getElementById('newPresetName');
    if (dialog) { dialog.classList.remove('hidden'); if (input) { input.value = ''; input.focus(); } }
}

function hideSavePresetDialog() {
    document.getElementById('presetSaveDialog')?.classList.add('hidden');
}

function saveNewPreset() {
    const input = document.getElementById('newPresetName');
    const name = input?.value?.trim();
    if (!name) { showToast('Enter a preset name', 'warning'); return; }
    if (builtInPresets[name.toLowerCase()]) { showToast('Cannot overwrite built-in preset', 'error'); return; }

    _userPresets[name] = Object.assign(getCurrentSettings(), { _version: PRESET_VERSION });
    try { localStorage.setItem('map2stl_userPresets', JSON.stringify(_userPresets)); }
    catch (_) { showToast('Could not save preset — storage full or unavailable', 'warning'); }

    updatePresetSelect();
    const select = document.getElementById('presetSelect');
    if (select) select.value = 'user:' + name;
    hideSavePresetDialog();
    showToast(`Preset "${name}" saved!`, 'success');
}

function deleteSelectedPreset() {
    const select = document.getElementById('presetSelect');
    if (!select || !select.value) { showToast('Select a preset to delete', 'warning'); return; }
    if (!select.value.startsWith('user:')) { showToast('Cannot delete built-in presets', 'warning'); return; }

    const name = select.value.substring(5);
    if (confirm(`Delete preset "${name}"?`)) {
        delete _userPresets[name];
        try { localStorage.setItem('map2stl_userPresets', JSON.stringify(_userPresets)); }
        catch (_) { showToast('Could not save preset — storage full or unavailable', 'warning'); }
        updatePresetSelect();
        showToast(`Preset "${name}" deleted`, 'info');
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Auto-save
// ─────────────────────────────────────────────────────────────────────────────

let _autoSaveTimer = null;
/** Region the pending debounced (or retry) save belongs to. */
let _pendingRegion = null;
/** Regions whose saved settings could not be read: autosave must not replace them with form values. */
const _blockedRegions = new Set();
/** Tail of the PUT chain: saves go out one at a time, in the order they were requested. */
let _saveChain = Promise.resolve();

/** True when a control has changed since the last successful save. */
let _dirty = false;

/** True while stored settings are being written into the form (not a user edit). */
let _applying = false;

/** Debounce between the last edit and the save. Short, so switching region rarely drops one. */
const AUTOSAVE_MS = 800;
/** Wait before retrying a failed save. */
const RETRY_MS = 5000;

/**
 * Settings save themselves; there is no Save button or auto-save switch
 * (design guidelines §1.5, 2026-10-01). Before, a 💾 button and an "Auto-save"
 * checkbox sat side by side, and with the box unticked an edit was lost on
 * reload. The header's #saveSettingsStatus says which state the settings are in:
 * "Saving…", "✓ Saved" or "⚠ Not saved" (retried every RETRY_MS).
 */
function _setStatus(state, text) {
    const el = document.getElementById('saveSettingsStatus');
    if (!el) return;
    el.textContent = text;
    el.className = `save-status ${state}`;
    el.title = state === 'failed'
        ? 'The server did not take the last change. Retrying; your edits stay in the form.'
        : '';
}

function _setDirty(dirty) {
    _dirty = dirty;
    if (dirty) _setStatus('pending', 'Saving…');
}

/** Write stored settings into the form without treating it as an edit. */
function _applyStored(settings) {
    _applying = true;
    try {
        applyAllSettings(settings);
    } finally {
        // applyAllSettings fires the same input/change events a user edit does,
        // some of them on the next tick; let those pass before listening again.
        setTimeout(() => {
            _applying = false;
            clearTimeout(_autoSaveTimer);
            _pendingRegion = null;
            _dirty = false;
            if (_blockedRegions.has(window.appState?.selectedRegion?.name)) {
                _setStatus('failed', '⚠ Settings not loaded; not saving');
            } else {
                _setStatus('saved', '✓ Saved');
            }
        }, 0);
    }
}

function setupAutoSave() {
    // Edit settings and the Extrude panel's export / puzzle settings are both
    // part of collectAllSettings(), so edits in either save.
    for (const id of ['demControlsInner', 'modelRightPanel']) {
        const container = document.getElementById(id);
        if (!container) continue;
        container.addEventListener('change', _scheduleAutoSave);
        container.addEventListener('input', _scheduleAutoSave);
    }

    // A save still pending in the debounce window, or failing: warn before the tab goes away.
    window.addEventListener('beforeunload', (e) => {
        if (!_dirty || !window.appState?.selectedRegion) return;
        e.preventDefault();
        e.returnValue = '';   // required by Chrome to show the native prompt
        return '';
    });
}

function _scheduleAutoSave() {
    if (_applying) return;
    const region = window.appState?.selectedRegion?.name;
    if (!region || _blockedRegions.has(region)) return;
    _setDirty(true);
    clearTimeout(_autoSaveTimer);
    _pendingRegion = region;
    _autoSaveTimer = setTimeout(() => _autoSave(region), AUTOSAVE_MS);
}

/** Stop autosave for *region* until its settings load, and say so. */
function _blockAutoSave(region) {
    _blockedRegions.add(region);
    if (_pendingRegion === region) { clearTimeout(_autoSaveTimer); _pendingRegion = null; }
    showToast('Could not load saved settings for this region; changes will not be saved until it loads.', 'error');
}

/**
 * Save now, under the CURRENT region's name, any edit still waiting in the debounce window.
 * selectCoordinate calls it before the form changes to another region's values.
 */
function flushPendingAutoSave() {
    const region = _pendingRegion;
    if (!region) return;
    clearTimeout(_autoSaveTimer);
    _pendingRegion = null;
    if (_blockedRegions.has(region) || window.appState?.selectedRegion?.name !== region) return;
    saveRegionSettings(region).catch(err => console.warn('Autosave flush failed:', err));
}

async function _autoSave(region) {
    if (_pendingRegion === region) _pendingRegion = null;
    if (_blockedRegions.has(region)) return;
    // The form now shows another region's settings: saving it under *region*
    // would overwrite that region with the new one's values.
    if (window.appState?.selectedRegion?.name !== region) return;
    try {
        await saveRegionSettings(region);
    } catch (err) {
        console.warn('Autosave failed:', err);
        clearTimeout(_autoSaveTimer);
        _pendingRegion = region;
        _autoSaveTimer = setTimeout(() => _autoSave(region), RETRY_MS);
    }
}

// ─────────────────────────────────────────────────────────────────────────────
// Expose on window
// ─────────────────────────────────────────────────────────────────────────────

window.initPresetProfiles = initPresetProfiles;
window.collectAllSettings = collectAllSettings;
window.loadServerDefaults = loadServerDefaults;
window.applyAllSettings = applyAllSettings;
window.saveRegionSettings = saveRegionSettings;
window.loadAndApplyRegionSettings = loadAndApplyRegionSettings;
// For edits outside the two watched panels (the Layers rail's switches, sliders and drags).
window.scheduleSettingsAutoSave = _scheduleAutoSave;
window.flushPendingAutoSave = flushPendingAutoSave;
