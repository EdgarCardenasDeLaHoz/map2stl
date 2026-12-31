/**
 * modules/layers/layer-cache.js — reset the layer state and the displays when the region changes
 * (moved out of app.js, F-GLOBALS step 13).
 */
import { EV, events } from '../core/events.js';
import { _setDemEmptyState } from '../dem/dem-main.js';
import { clearAllLayerBuffers } from './stacked-layers.js';
import { clearLastWaterMaskData } from './water-mask.js';
import { clearWaterHydrology } from './water-hydrology-combined.js';
import { cancelTrailsLoad, clearTrails } from './trails-overlay.js';

/**
 * Clear all cached layer data
 * Call this when changing regions to prevent stale data
 */
export function clearLayerCache() {
    window.appState.lastDemData = null;
    clearLastWaterMaskData();
    clearWaterHydrology();
    window.appState.currentDemBbox = null;
    window.appState.selectedCityBuildingIndex = null;
    _setDemEmptyState(true);
    // The old DEM's request is what the export, composite and hydrology routes
    // read dem_id from, so it must not outlive its DEM: without this a failed
    // or cancelled load leaves them building the previous region.
    window.appState.lastDemRequest = null;
    window.appState.lastDemEmpty = null;
    window.appState.generatedModelData = null;
    window.appState.originalDemValues = null;  // Reset so next Apply uses new region's data
    window.appState.curveDataVmin = null;  // Reset stable curve coordinate system
    window.appState.curveDataVmax = null;

    // Reset layer tracking
    window.appState.layerBboxes = { dem: null, water: null, landCover: null };
    window.appState.layerStatus = { dem: 'empty', water: 'empty', landCover: 'empty' };
    window.appState.cityRasterSourceCanvas = null;
    window.appState.compositeDemSourceCanvas = null;
    window.appState.compositeCityRaster = null;
    window.appState.satImgSourceCanvas = null;
    window.appState._satImgRawCanvas = null;
    window.appState._satImgBbox = null;
    window.appState.satEsaLoaded = false;
    window.appState.waterHydrologyCanvas = null;

    // A slow trails (Overpass) query started for the old region must not paint
    // over the new one.
    cancelTrailsLoad();
    clearTrails();
    window.appState.trailsSourceCanvas = null;
    window.appState.lastTrailsData = null;

    // Free all DOM layer buffer canvases and reset the stacked view
    clearAllLayerBuffers();

    // Update status indicators
    events.emit(EV.STATUS_UPDATE);
}


/**
 * Clear any visual layer displays from the UI (DEM, water, satellite, combined)
 * Call this when changing regions so previously-loaded images/overlays are removed.
 */
export function clearLayerDisplays() {
    const placeholders = {
        demImage: '<p style="text-align:center;padding:50px;color:var(--text-dim);">Select a region to view DEM</p>',
        waterMaskImage: '<p style="text-align:center;padding:50px;color:var(--text-dim);">Select a region to view water mask</p>',
        satelliteImage: '<p style="text-align:center;padding:50px;color:var(--text-dim);">Select a region to view land cover</p>',
        combinedImage: '<p style="text-align:center;padding:50px;color:var(--text-dim);">Select a region to view combined layers</p>'
    };

    Object.keys(placeholders).forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            // remove any attached canvases or images
            el.innerHTML = placeholders[id];
        }
    });

    // remove any gridline overlays
    document.querySelectorAll('.dem-gridlines-overlay').forEach(n => n.remove());
}


/**
 * Get current bounding box as object
 */
export function getCurrentBboxObject() {
    let bounds;
    const boundingBox = window.appState.boundingBox;
    const selectedRegion = window.appState.selectedRegion;
    if (boundingBox) {
        // boundingBox is a Leaflet layer (L.rectangle) — extract its LatLngBounds
        bounds = typeof boundingBox.getBounds === 'function'
            ? boundingBox.getBounds()
            : boundingBox;
    } else if (selectedRegion) {
        return {
            north: selectedRegion.north,
            south: selectedRegion.south,
            east: selectedRegion.east,
            west: selectedRegion.west
        };
    } else {
        return null;
    }

    return {
        north: bounds.getNorth(),
        south: bounds.getSouth(),
        east: bounds.getEast(),
        west: bounds.getWest()
    };
}


/**
 * Check if a layer's bbox matches current bbox
 */
export function isLayerCurrent(layerName) {
    const currentBbox = getCurrentBboxObject();
    const layerBbox = window.appState.layerBboxes[layerName];

    if (!currentBbox || !layerBbox) return false;

    const epsilon = 0.0001;
    return Math.abs(currentBbox.north - layerBbox.north) < epsilon &&
        Math.abs(currentBbox.south - layerBbox.south) < epsilon &&
        Math.abs(currentBbox.east - layerBbox.east) < epsilon &&
        Math.abs(currentBbox.west - layerBbox.west) < epsilon;
}
