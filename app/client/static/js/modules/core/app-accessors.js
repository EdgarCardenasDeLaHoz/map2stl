/**
 * modules/core/app-accessors.js — get/set pairs over window.appState (F-GLOBALS step 13).
 *
 * The Explore map, the globe and the sidebar register their instances in appState through these
 * (Vue components and legacy modules import them; they used to be `window.getMap` and friends).
 * Prefer reading `window.appState.<key>` directly in new code; these exist so a caller can name
 * the intent. Nothing here keeps state of its own.
 */

export const getBoundingBox = () => window.appState?.boundingBox;
export const setBoundingBox = (b) => { window.appState.boundingBox = b; };
export const setCoordinatesData = (d) => { window.appState.coordinatesData = d; };
export const setSelectedRegion = (r) => { window.appState.selectedRegion = r; };
export const getSelectedRegion = () => window.appState?.selectedRegion;
export const setMap = (m) => { window.appState.map = m; };
export const getMap = () => window.appState?.map;
export const setPreloadedLayer = (l) => { window.appState.preloadedLayer = l; };
export const getPreloadedLayer = () => window.appState?.preloadedLayer;
export const setEditMarkersLayer = (l) => { window.appState.editMarkersLayer = l; };
export const getEditMarkersLayer = () => window.appState?.editMarkersLayer;
export const setDrawnItems = (d) => { window.appState.drawnItems = d; };
export const getDrawnItems = () => window.appState?.drawnItems;
export const setGlobeScene = (s) => { window.appState.globeScene = s; };
export const getGlobeScene = () => window.appState?.globeScene;
export const setGlobe = (g) => { window.appState.globe = g; };
export const setSidebarState = (s) => { window.appState.sidebarState = s; };
export const getSidebarState = () => window.appState?.sidebarState;
export const getWaterOpacity = () => window.appState?.waterOpacity;
