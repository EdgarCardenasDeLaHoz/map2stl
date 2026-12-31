/**
 * constants.js — shared constants (F-GLOBALS step 4). Import these; do not read them off window.
 */

// Single source of truth for the city/building-data region-size limit.
// Previously the manual "Load Cities" button, its disable-gate, and the bulk
// loadAllLayers() path each hardcoded their own number (10 in two places, 15
// in the third) — unified here so they can never drift apart again.
export const CITY_MAX_DIAG_KM = 10;

// Above CITY_MAX_DIAG_KM, city data is not skipped outright — a coarser tier
// (roads + water + large buildings only, no walls/small-building detail)
// fetches up to this larger diagonal instead. Must match
// config.MAX_BBOX_DIAGONAL_KM_COARSE server-side.
export const CITY_COARSE_MAX_DIAG_KM = 25;

/** Metres per degree of longitude at the equator. */
export const GEO_M_PER_DEG_LON = 111320;
/** Metres per degree of latitude (roughly constant). */
export const GEO_M_PER_DEG_LAT = 110540;

/**
 * CSS selector for the primary DEM canvas inside #demImage.
 * Excludes overlay canvases (gridlines, city, water, sat).
 */
export const DEM_CANVAS_SELECTOR = 'canvas:not(.dem-gridlines-overlay):not(.city-dem-overlay):not(.water-dem-overlay):not(.sat-dem-overlay)';

/** Most toasts on screen at once; older ones are dropped (see toastDropIndex). */
export const TOAST_MAX_VISIBLE = 3;
