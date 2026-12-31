/**
 * modules/events/event-listeners-map.js
 *
 * DEM display, Edit's terrain overlays and grid, and bbox fine-tune event listeners.
 * (The Explore map controls, draw tool and globe are Vue: vue/explore/.)
 *
 * Exposes on window:
 *   window._setupMapAndDemListeners()
 *   window._setupBboxListeners()
 */
import {
    endProjectionPreview, isProjectionPreviewActive, markPreviewDemLanded, projTiming, projTimingStart,
    releaseProjectionPreview, settlePreviewLayer, startProjectionPreview,
} from '../dem/projection-preview.js';
import { afterPaint, awaitNewestDemLoad } from '../dem/projection-switch.js';
import { nextDemGrid } from '../layers/hydrology-print.js';
import { EV, events } from '../core/events.js';
import { emitStackUpdate, getBboxCoords, getProjectionParams } from '../core/ui-helpers.js';
import { showToast } from '../core/ui-helpers.js';
import { api } from '../core/api.js';
import { setBboxInputValues, setBboxRectangle, toggleBboxMiniMap } from '../map/bbox-panel.js';
import { _invalidateLutCache, loadSatelliteRGBImage, updatePrintDimensions } from '../dem/dem-main.js';
import { drawGridlinesOverlay, recolorDEM, rescaleDEM } from '../dem/dem-gridlines.js';
import { loadDEM } from '../dem/dem-main.js';
import { drawLayerGrid, getActiveLayers, getLayerSourceCanvases, setGridPixelMode } from '../layers/stacked-layers.js';
import { prefetchCompositeHydro } from '../layers/composite-dem.js';
import { loadCityRaster, renderCityOnDEM, renderCityOverlay } from '../layers/city-render.js';
import { _invalidateCityCache } from '../layers/city-overlay.js';
import { loadWaterMask } from '../layers/water-mask.js';
import { loadBorders } from '../layers/borders-overlay.js';
import { loadWaterHydrology } from '../layers/water-hydrology-combined.js';
import { loadTrails } from '../layers/trails-overlay.js';
import { loadEsaLandCover } from '../layers/water-mask.js';

window._setupMapAndDemListeners = function _setupMapAndDemListeners() {
    let _colormapTimer = null;
    document.getElementById('demColormap')?.addEventListener('change', () => {
        _invalidateLutCache();
        events.emit(EV.COLORMAP_CHANGE);
        clearTimeout(_colormapTimer);
        _colormapTimer = setTimeout(() => recolorDEM(), 50);
    });

    // DEM source params — sync new DOM inputs into appState.demParams so loadDEM picks them up.
    // These inputs replaced the old pipeline panel + model terrain settings duplicates.
    document.getElementById('paramDepthScale')?.addEventListener('change', e => {
        const v = parseFloat(e.target.value);
        if (!isNaN(v)) window.appState.demParams.depthScale = v;
    });
    document.getElementById('paramWaterScale')?.addEventListener('change', e => {
        const v = parseFloat(e.target.value);
        if (!isNaN(v)) window.appState.demParams.waterScale = v;
    });
    document.getElementById('paramSubtractWater')?.addEventListener('change', e => {
        window.appState.demParams.subtractWater = e.target.checked;
    });
    document.getElementById('exportModelHeight')?.addEventListener('change', e => {
        const v = parseFloat(e.target.value);
        if (!isNaN(v)) window.appState.demParams.height = v;
    });
    document.getElementById('exportBaseHeight')?.addEventListener('change', e => {
        const v = parseFloat(e.target.value);
        if (!isNaN(v)) window.appState.demParams.base = v;
        updatePrintDimensions();
    });
    document.getElementById('exportEngraveLabel')?.addEventListener('change', () => {
        const row = document.getElementById('exportLabelTextRow');
        if (row) row.style.display = document.getElementById('exportEngraveLabel').checked ? 'block' : 'none';
    });
    document.getElementById('exportContours')?.addEventListener('change', () => {
        const p = document.getElementById('exportContoursParams');
        if (p) p.style.display = document.getElementById('exportContours').checked ? 'block' : 'none';
    });

    const projSelect = document.getElementById('paramProjection');
    const clipChk = document.getElementById('paramClipNans');
    if (projSelect) {
        const projDescriptions = {
            'none': 'No correction — raw lat/lon grid displayed as-is.',
            'cosine': 'Horizontal scaling by cos(latitude). Correct east-west distances.',
            'mercator': 'Web Mercator — conformal; vertical stretching increases towards poles.',
            'equidistant': 'Equidistant Cylindrical — preserves distances along meridians.',
            'lambert': 'Lambert Cylindrical Equal-Area — preserves area at the cost of shape.',
            'sinusoidal': 'Sinusoidal — pseudocylindrical equal-area; each row scaled by cos(lat).',
            'miller': 'Miller Cylindrical — compromise; Mercator-like with less polar exaggeration.',
            'gall': 'Gall Stereographic — compromise cylindrical; balanced shape/area distortion.',
            'laea': 'Lambert azimuthal equal-area — preserves area; no shear on big regions (EPSG:3035 style).',
            'lcc': 'Lambert conic conformal — preserves local shapes; flat at the two standard parallels.',
        };
        const _syncClipToggleState = () => {
            if (!clipChk) return;
            const noProjection = projSelect.value === 'none';
            clipChk.disabled = noProjection;
            const label = clipChk.closest('label');
            if (label) label.classList.toggle('disabled', noProjection);
            clipChk.title = noProjection
                ? 'Clip edges has no effect when projection is None.'
                : 'Strip all-NaN border rows/columns introduced by projection warping.';
        };
        _syncClipToggleState();

        let _projChangeTimer = null;
        /** performance.now() of the last change event: a pick within 80 ms of it is a burst. */
        let _lastProjChange = -Infinity;
        // Every pick gets a number; only the newest pick's responses may finish the reload
        // or settle a layer of its preview (an older pick's requests are aborted by the
        // loaders, which drop an in-flight request when the key changes).
        let _projPick = 0;
        // Which layers the reload must re-fetch, read once when a reload starts: a pick made
        // while one is running finds them cleared by loadDEM's clearLayerCache.
        let _reloadLayers = null;
        /** The pick the preview was last warped for (a burst warps before it fetches). */
        let _previewedPick = 0;

        /** Raster size of the DEM the preview was taken from (its longest side). */
        let _previewDim = 0;

        /**
         * The loaded DEM's box, projection and raster size, or null when none is loaded. Read
         * it before loadDEM: its clearLayerCache nulls lastDemData, currentDemBbox and
         * lastDemRequest synchronously, before its first await.
         * @returns {{bbox:object, from:object, dim:number}|null}
         */
        const _loadedFrame = () => {
            const st = window.appState;
            const dem = st.lastDemData;
            const req = st.lastDemRequest;
            if (!dem || !req?.dem) return null;
            return {
                bbox: st.currentDemBbox || req.bbox,
                // The loaded layers are in the projection the DEM was fetched with.
                from: { projection: req.dem.projection || 'none', maintainDimensions: !!req.dem.maintain_dimensions },
                dim: Math.max(dem.width || 0, dem.height || 0) || req.dem.dim,
            };
        };

        /**
         * Re-draw the loaded layers in the newly picked projection. `sources` and `frame` must
         * be read before loadDEM runs: it detaches the DEM canvas and clears the loaded DEM.
         */
        const _previewPick = (pick, sources = getLayerSourceCanvases(), frame = _loadedFrame()) => {
            let from = null, bbox = null;
            if (!isProjectionPreviewActive()) {
                if (!frame) return false;
                ({ bbox, from } = frame);
                _previewDim = frame.dim;
            }
            // A pick made while a preview shows re-warps the same loaded pixels (bbox/from ignored).
            // The module shows the "Preview · loading layers…" pill (DemContainer.vue).
            _previewedPick = pick;
            return startProjectionPreview({
                pick, bbox, from, to: getProjectionParams(), dim: _previewDim, sources,
            });
        };

        /** Log when a request starts and when it lands (window.DEBUG_PROJ_TIMING). */
        const _timed = (what, promise) => {
            projTiming(`${what} request`);
            return Promise.resolve(promise).finally(() => projTiming(`${what} landed`));
        };

        /**
         * Re-fetch every loaded layer in the picked projection; the preview stands in meanwhile.
         * The DEM request goes out first, then the warp is drawn and painted, then the other
         * requests go out in parallel: Rivers & lakes, Borders, Trails and the composite's
         * rivers/lakes merge, whose parameters do not need the new DEM (the grid is the form's
         * dim and source, hydrology-print.js nextDemGrid), and the water mask and land cover.
         * They used to wait for the DEM to land (DEM_LOADED), ~1.5 s on Colombia. The warp used
         * to run after their synchronous parts, which held it back ~1 s on Europa (a cached
         * land-cover grid re-renders synchronously, water-mask.js loadEsaLandCover).
         * A newer loadDEM that aborts this one (a Detail change with auto-reload) is waited for,
         * not taken for a failure (projection-switch.js awaitNewestDemLoad).
         */
        const _switchProjection = async (pick) => {
            const st = window.appState;
            if (!_reloadLayers) {
                if (!st.lastDemData) return;  // nothing loaded yet
                // Snapshot which layers were loaded BEFORE loadDEM runs, because
                // loadDEM calls clearLayerCache() which nulls lastWaterMaskData,
                // satImgSourceCanvas, and layerBboxes — making the conditions below
                // evaluate to false if checked after the await.
                _reloadLayers = {
                    water: !!st.lastWaterMaskData,
                    landCover: !!st.layerBboxes?.landCover,
                    sat: !!st.satImgSourceCanvas,
                    // satEsaLoaded tracks the GEE/ESA overlay from loadSatelliteImage
                    // (auto-loaded on region select). Cleared by clearLayerCache.
                    satEsa: !!st.satEsaLoaded,
                    // cityRasterSourceCanvas (cleared by clearLayerCache) rather than
                    // osmCityData (not cleared): re-fetch only when the raster was loaded.
                    city: !!st.cityRasterSourceCanvas,
                    cityPolygons: !!st.osmCityData,
                };
            }
            const had = _reloadLayers;
            // Read before loadDEM: it detaches the DEM canvas and clears the loaded DEM.
            const sources = getLayerSourceCanvases() || {};
            const previewMe = _previewedPick !== pick;
            const frame = previewMe ? _loadedFrame() : null;
            const active = getActiveLayers() || new Set();
            // The box and grid loadDEM is about to fetch (dem-main.js loadDEM reads the same).
            const coords = getBboxCoords(window.getBoundingBox?.(), st.selectedRegion);
            const grid = nextDemGrid();

            showToast('Projection changed — re-fetching layers…', 'info');

            // Re-fetch DEM with new projection param (includes water if subtract_water).
            const demLoad = _timed('dem', loadDEM());
            const demController = loadDEM._controller;

            // Show the new shape now: the loaded layers warped in the browser
            // (modules/dem/projection-preview.js). loadDEM has cleared the stack: redraw it
            // on the next frame, and let that frame paint before any other loader runs.
            if (previewMe) _previewPick(pick, sources, frame);
            emitStackUpdate();
            await afterPaint();
            if (pick !== _projPick) return;           // a newer pick re-fetches everything

            // Layers that reload on their own (they used to wait for DEM_LOADED): each settles
            // its preview when its own fetch finishes, with a picture, with none or failed.
            const pending = new Set();
            const own = (mode, load, on = active.has(mode)) => {
                if (!on) return;
                pending.add(mode);
                let run;
                try { run = load(); } catch (e) { run = Promise.reject(e); }
                return _timed(mode, run)
                    .catch((e) => console.warn(`[projection] ${mode} reload:`, e))
                    .finally(() => { if (settlePreviewLayer(mode, pick)) emitStackUpdate(); });
            };
            if (coords) {
                own('Borders', () => loadBorders({ activate: false, bbox: coords, dim: grid.dim }));
                own('WaterHydrology', () => loadWaterHydrology({ grid }));
                own('Trails', () => loadTrails({ activate: false }));
                const merge = prefetchCompositeHydro({ bbox: coords, grid });
                if (merge) _timed('composite dem-merge', merge);
            }
            // Water mask and land cover read the box and their own resolution controls, not the
            // DEM, so they go out now too (they waited for the DEM: landCover landed last, 4 s).
            // loadSatelliteImage is loadEsaLandCover: one call, or the second aborts the first.
            const early = [];
            if (had.water) early.push(_timed('water', loadWaterMask()));
            if (had.landCover || had.satEsa) early.push(own('Sat', () => loadEsaLandCover(), true));

            // Layers that reload on their own keep their preview until they settle: release, not end.
            const finish = (failed) => {
                _reloadLayers = null;
                if (failed) endProjectionPreview();
                else releaseProjectionPreview(getLayerSourceCanvases(), pending);
                emitStackUpdate();
            };

            const dem = await awaitNewestDemLoad(demLoad, demController, {
                loader: loadDEM,
                hasDem: () => !!window.appState.lastDemData,
                isCurrent: () => pick === _projPick,
            });
            if (dem === 'stale') return;              // a newer pick owns the map now
            if (dem === 'failed') { finish(true); return; }   // failed or cancelled
            markPreviewDemLanded(getLayerSourceCanvases());
            emitStackUpdate();

            // Re-fetch other layers that were already loaded
            const tasks = [...early];
            if (had.sat) tasks.push(_timed('sat', loadSatelliteRGBImage()));
            if (had.city) tasks.push(_timed('city', loadCityRaster()));
            if (tasks.length) await Promise.allSettled(tasks);
            if (pick !== _projPick) return;

            // City polygon overlays are frontend-rendered; force cache invalidation + redraw
            // so projection changes are reflected immediately even without refetch.
            if (had.cityPolygons) {
                _invalidateCityCache();
                renderCityOverlay();
                renderCityOnDEM();
            }
            finish();

            requestAnimationFrame(() => updatePrintDimensions());
        };

        projSelect.addEventListener('change', () => {
            // Update description immediately — zero cost
            const desc = document.getElementById('projectionDescription');
            if (desc) desc.textContent = projDescriptions[projSelect.value] || '';
            _syncClipToggleState();

            const pick = ++_projPick;
            projTimingStart();
            clearTimeout(_projChangeTimer);
            const now = performance.now();
            const burst = now - _lastProjChange < 80;
            _lastProjChange = now;
            // Projection is applied server-side: re-fetch every loaded layer so all canvases
            // arrive pre-projected and aligned. A single pick fetches at once; a burst of picks
            // (arrow keys through the list) shows each one now and fetches the last, 80 ms on.
            if (!burst) { _switchProjection(pick); return; }
            if (_previewPick(pick)) emitStackUpdate();
            _projChangeTimer = setTimeout(() => _switchProjection(pick), 80);
        });
    }

    // Clip-edges checkbox also triggers refetch (projection-related param)
    let _clipNansTimer = null;
    document.getElementById('paramClipNans')?.addEventListener('change', () => {
        const proj = document.getElementById('paramProjection')?.value || 'none';
        if (proj === 'none') {
            showToast('Clip edges only applies when a projection is enabled.', 'info');
            return;
        }
        clearTimeout(_clipNansTimer);
        _clipNansTimer = setTimeout(() => {
            document.getElementById('paramProjection')?.dispatchEvent(new Event('change'));
        }, 80);
    });

    document.getElementById('applyRescaleBtn')?.addEventListener('click', () => {
        const minVal = parseFloat(document.getElementById('rescaleMin').value);
        const maxVal = parseFloat(document.getElementById('rescaleMax').value);
        if (isNaN(minVal) || isNaN(maxVal)) { showToast('Enter valid min and max values', 'warning'); return; }
        if (minVal >= maxVal) { showToast('Min must be less than max', 'warning'); return; }
        rescaleDEM(minVal, maxVal);
    });

    document.getElementById('mapTileLayer')?.addEventListener('change', e => {
        window.setTileLayer?.(e.target.value);
        showToast(`Map style: ${e.target.options[e.target.selectedIndex].text}`, 'info');
    });

    // Edit's own terrain switch. The Explore Map menu (vue/explore/MapMenu.vue) drives the same
    // overlay through leafletMap.ts and ExploreMap.vue mirrors its state into these inputs.
    document.getElementById('showTerrainOverlay')?.addEventListener('change', e => {
        const on = e.target.checked;
        window.toggleTerrainOverlay?.(on);
        showToast(on ? 'Terrain relief enabled' : 'Terrain relief disabled', 'info');
    });

    document.getElementById('gridPixelModeBtn')?.addEventListener('click', () => {
        const btn = document.getElementById('gridPixelModeBtn');
        const on = btn?.classList.toggle('active');
        setGridPixelMode(!!on);
    });

    // Gridline controls in View -> Canvas should update overlays immediately.
    const _refreshGridlines = () => {
        drawGridlinesOverlay('demImage');
        drawGridlinesOverlay('inlineLayersCanvas');
        drawLayerGrid();
        events.emit(EV.STACKED_UPDATE);
    };
    // Show which spacing inputs apply: Auto -> line count; Kilometres -> preset (+ custom);
    // Degrees -> custom number. Same for the true grid's mode.
    const _syncSpacingRows = () => {
        const mode = document.getElementById('gridUnitMode')?.value;
        const km = mode === 'km' || mode === 'meters';
        const preset = document.getElementById('gridMetersSpacing')?.value;
        document.getElementById('gridCountRow')?.classList.toggle('hidden', mode !== 'auto');
        document.getElementById('gridMetersSpacingRow')?.classList.toggle('hidden', !km);
        document.getElementById('gridCustomRow')?.classList.toggle('hidden', !(mode === 'degrees' || (km && preset === 'custom')));
        const unit = document.getElementById('gridSpacingUnit');
        if (unit) unit.textContent = km ? 'km' : '°';
        const rMode = document.getElementById('realGridMode')?.value;
        const rFixed = rMode === 'km' || rMode === 'degrees';
        document.getElementById('realGridSpacing')?.classList.toggle('hidden', !rFixed);
        const rUnit = document.getElementById('realGridUnit');
        if (rUnit) { rUnit.classList.toggle('hidden', !rFixed); rUnit.textContent = rMode === 'km' ? 'km' : '°'; }
    };
    window.syncGridSpacingRows = _syncSpacingRows;
    _syncSpacingRows();
    const _onGridChange = () => { _syncSpacingRows(); _refreshGridlines(); };
    // Every grid control redraws at once: selects/checkboxes on change, sliders/colours/numbers on input.
    ['gridlineCount', 'showGridlines', 'gridUnitMode', 'gridMetersSpacing', 'showPixelGrid', 'showRealGrid', 'realGridMode']
        .forEach(id => document.getElementById(id)?.addEventListener('change', _onGridChange));
    ['gridSpacingValue', 'gridLineColor', 'gridLineOpacity', 'pixelGridSpacing', 'pixelGridColor', 'pixelGridOpacity',
        'realGridSpacing', 'realGridColor', 'realGridOpacity']
        .forEach(id => document.getElementById(id)?.addEventListener('input', _refreshGridlines));

    document.getElementById('terrainOverlayOpacity')?.addEventListener('input', e => {
        const val = e.target.value;
        document.getElementById('terrainOpacityValue').textContent = `${val}%`;
        window.setTerrainOverlayOpacity?.(Number(val));
    });

    document.getElementById('paramDim')?.addEventListener('input', () => {
        const val = parseInt(document.getElementById('paramDim').value);
        const w = document.getElementById('demResWarning');
        if (w) w.style.display = val > 500 ? 'block' : 'none';
    });
    document.getElementById('waterResolution')?.addEventListener('change', () => {
        const val = parseInt(document.getElementById('waterResolution').value);
        const w = document.getElementById('waterResWarning');
        if (w) w.style.display = val >= 500 ? 'block' : 'none';
        // In merged mode, only the combined button should trigger network loads.
        const hasCombinedLoader = !!document.getElementById('loadWaterHydrologyBtn');
        if (!hasCombinedLoader) {
            loadWaterMask();
        }
    });
    /**
     * Wire a load button to an async action with disable-while-loading guard.
     * @param {string} btnId  - Element ID of the button
     * @param {Function} fn   - Async action to invoke on click
     * @param {Function} [before] - Optional sync setup to run before fn (receives btn)
     */
    function _asyncBtn(btnId, fn, before) {
        document.getElementById(btnId)?.addEventListener('click', async () => {
            const btn = document.getElementById(btnId);
            const label = btn?.textContent;
            if (btn) { btn.disabled = true; btn.textContent = '⏳'; }
            before?.(btn);
            try { await fn(); }
            finally { if (btn) { btn.disabled = false; btn.textContent = label || '⟳ Load'; } }
        });
    }

    // --- Quick-load resolution labels ---
    // Sync the quick-load bar labels with the actual resolution controls in fetch sections.
    // Fetch section load buttons
    // loadWaterHydrologyBtn and related wired in event-listeners.js
    // loadSatImgBtn wired in app-setup.js (also switches to SatImg mode)
    _asyncBtn('loadDemBtn', () => loadDEM());
    _asyncBtn('loadEsaBtn', () => loadEsaLandCover());
    // "Sharpen edges" changes what the server returns: reload a land cover already shown.
    document.getElementById('esaRefine')?.addEventListener('change', () => {
        if (window.appState?.lastEsaData) loadEsaLandCover();
    });
    // Satellite clear button
    document.getElementById('clearSatImgBtn')?.addEventListener('click', () => {
        window.appState.satImgSourceCanvas = null;
        window.appState._satImgRawCanvas = null;
        events.emit(EV.STACKED_UPDATE);
        showToast('Satellite layer cleared', 'info');
    });
};

window._setupBboxListeners = function _setupBboxListeners() {
    /** Read the four bbox input fields. Returns { n, s, e, w } as floats (may be NaN). */
    function _readBboxInputs() {
        return {
            n: parseFloat(document.getElementById('bboxNorth')?.value),
            s: parseFloat(document.getElementById('bboxSouth')?.value),
            e: parseFloat(document.getElementById('bboxEast')?.value),
            w: parseFloat(document.getElementById('bboxWest')?.value),
        };
    }

    const bboxReloadBtn = document.getElementById('bboxReloadBtn');
    bboxReloadBtn?.addEventListener('click', () => {
        const { n, s, e, w } = _readBboxInputs();
        if (isNaN(n) || isNaN(s) || isNaN(e) || isNaN(w)) {
            showToast('Invalid coordinates', 'error'); return;
        }
        const nc = Math.max(-90, Math.min(90, n));
        const sc = Math.max(-90, Math.min(90, s));
        const ec = Math.max(-180, Math.min(180, e));
        const wc = Math.max(-180, Math.min(180, w));
        if (nc !== n || sc !== s || ec !== e || wc !== w) {
            showToast('Coordinates clamped to valid range', 'warning');
        }
        setBboxInputValues(nc, sc, ec, wc);
        if (nc <= sc) {
            showToast('North must be greater than South', 'error'); return;
        }
        if (ec <= wc) {
            showToast('East must be greater than West', 'error'); return;
        }
        let selectedRegion = window.appState.selectedRegion;
        if (!selectedRegion) selectedRegion = { name: null };
        selectedRegion = { ...selectedRegion, north: nc, south: sc, east: ec, west: wc };
        window.setSelectedRegion?.(selectedRegion);
        window.appState.selectedRegion = selectedRegion;
        window.appState.currentDemBbox = { north: nc, south: sc, east: ec, west: wc };
        setBboxRectangle(nc, sc, ec, wc);
        window.clearLayerCache?.();
        window.loadAllLayers?.();
    });

    ['bboxNorth', 'bboxSouth', 'bboxEast', 'bboxWest'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        // Enter key triggers full reload
        el.addEventListener('keydown', ev => {
            if (ev.key === 'Enter') bboxReloadBtn?.click();
        });
        // Live map rectangle update on every keystroke (no DEM reload)
        el.addEventListener('input', () => {
            const { n, s, e, w } = _readBboxInputs();
            // Visual validation feedback on inputs
            const nEl = document.getElementById('bboxNorth');
            const sEl = document.getElementById('bboxSouth');
            const eEl = document.getElementById('bboxEast');
            const wEl = document.getElementById('bboxWest');
            const latOk = !isNaN(n) && !isNaN(s) && n > s
                && n >= -90 && n <= 90 && s >= -90 && s <= 90;
            const lonOk = !isNaN(e) && !isNaN(w) && e > w
                && e >= -180 && e <= 180 && w >= -180 && w <= 180;
            if (nEl) nEl.style.borderColor = latOk ? '' : '#e74c3c';
            if (sEl) sEl.style.borderColor = latOk ? '' : '#e74c3c';
            if (eEl) eEl.style.borderColor = lonOk ? '' : '#e74c3c';
            if (wEl) wEl.style.borderColor = lonOk ? '' : '#e74c3c';
            if (!latOk || !lonOk) return;
            // Updates the rectangle in place, so typing does not churn a layer
            // per keystroke.
            setBboxRectangle(n, s, e, w);
        });
    });

    // Empty-state Load DEM button — same action as bboxReloadBtn
    document.getElementById('emptyStateLoadBtn')?.addEventListener('click', () => bboxReloadBtn?.click());

    document.getElementById('editBboxOnMapBtn')
        ?.addEventListener('click', () => toggleBboxMiniMap());

    document.getElementById('saveBboxBtn')?.addEventListener('click', async () => {
        const selectedRegion = window.appState.selectedRegion;
        if (!selectedRegion?.name) { showToast('No region selected', 'error'); return; }
        const { n, s, e, w } = _readBboxInputs();
        if (isNaN(n) || isNaN(s) || isNaN(e) || isNaN(w)) {
            showToast('Invalid coordinates', 'error'); return;
        }
        try {
            const { error } = await api.regions.update(selectedRegion.name, {
                name: selectedRegion.name,
                label: selectedRegion.label || '',
                // The server writes every column: omitting this would null the description.
                description: selectedRegion.description ?? null,
                north: n, south: s, east: e, west: w,
            });
            if (error) throw new Error(error);
            selectedRegion.north = n; selectedRegion.south = s;
            selectedRegion.east = e; selectedRegion.west = w;
            showToast('Bbox saved', 'success');
            await window.loadCoordinates?.();
        } catch (err) {
            showToast('Save failed: ' + err.message, 'error');
        }
    });
};
