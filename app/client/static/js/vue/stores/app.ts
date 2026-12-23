import { defineStore } from 'pinia';
import type {
    Region, PrintedModels, DemData, WaterMaskData, BBox,
    LayerBboxes, LayerStatus, DemParams, LandCoverConfig,
    CurvePoint, OsmCityData,
} from './types';

// Default land-cover config — matches app.js initialisation
const DEFAULT_LAND_COVER: LandCoverConfig = {
    10: { name: 'Tree Cover', color: [0, 100, 0], elevation: 0.10 },
    20: { name: 'Shrubland', color: [255, 187, 34], elevation: 0.05 },
    30: { name: 'Grassland', color: [255, 255, 76], elevation: 0.02 },
    40: { name: 'Cropland', color: [240, 150, 255], elevation: 0.00 },
    50: { name: 'Built-up', color: [250, 0, 0], elevation: 0.15 },
    60: { name: 'Bare/Sparse', color: [180, 180, 180], elevation: 0.00 },
    70: { name: 'Snow/Ice', color: [240, 240, 240], elevation: 0.00 },
    80: { name: 'Water', color: [0, 100, 200], elevation: -0.10 },
    90: { name: 'Wetland', color: [0, 150, 160], elevation: -0.02 },
    95: { name: 'Mangroves', color: [0, 207, 117], elevation: 0.00 },
    100: { name: 'Moss/Lichen', color: [250, 230, 160], elevation: 0.00 },
    0: { name: 'No Data/Ocean', color: [0, 50, 150], elevation: -0.15 },
};

export const useAppStore = defineStore('app', {
    state: () => ({
        // ── Map & globe instances ───────────────────────────────────────────
        map: null as unknown,
        globeScene: null as unknown,
        globe: null as unknown,
        drawnItems: null as unknown,
        preloadedLayer: null as unknown,
        editMarkersLayer: null as unknown,
        boundingBox: null as unknown,

        // ── Region ────────────────────────────────────────────────────────────
        selectedRegion: null as Region | null,
        coordinatesData: [] as Region[],
        // GET /api/regions/printed (modules/regions/printed-models.js); null until loaded.
        printedModels: null as PrintedModels | null,

        // ── DEM & layers ──────────────────────────────────────────────────────
        lastDemData: null as DemData | null,
        currentDemBbox: null as BBox | null,
        lastWaterMaskData: null as WaterMaskData | null,
        layerBboxes: { dem: null, water: null, landCover: null } as LayerBboxes,
        layerStatus: { dem: 'empty', water: 'empty', landCover: 'empty' } as LayerStatus,

        // ── DEM parameters ────────────────────────────────────────────────────
        demParams: {
            dim: 600,
            depthScale: 0.5,
            waterScale: 0.05,
            subtractWater: true,
            satScale: 500,
            height: 10,
            base: 2,
        } as DemParams,

        // ── Appearance ────────────────────────────────────────────────────────
        landCoverConfig: JSON.parse(JSON.stringify(DEFAULT_LAND_COVER)) as LandCoverConfig,
        landCoverConfigDefaults: JSON.parse(JSON.stringify(DEFAULT_LAND_COVER)) as LandCoverConfig,
        waterOpacity: 0.7,
        // Edit-tab view rotation, degrees clockwise in (-180, 180]; display only
        // (modules/layers/view-rotation.js). Saved per viewer in localStorage.
        viewRotation: 0,
        // Smooth river channels (export request vector_rivers / _min_depth_mm), as the
        // last export sent them; the controls are #compositeVectorRivers(MinDepthMm).
        vectorRivers: 'auto' as 'auto' | boolean,
        vectorRiversMinDepthMm: 0.1,
        curvePoints: [{ x: 0, y: 0 }, { x: 1, y: 1 }] as CurvePoint[],
        activeCurvePreset: 'linear',
        originalDemValues: null as Float32Array | null,
        curveDataVmin: null as number | null,
        curveDataVmax: null as number | null,

        // ── City / canvas source refs (markRaw — never made deeply reactive) ──
        osmCityData: null as OsmCityData | null,
        // Street View heights setting of the city requests (modules/layers/pano-heights.js).
        // Colours of the preview buildings: 'source' (by height source) or 'plain'; hover card under the mouse.
        heightColours: 'source' as 'source' | 'plain',
        heightHover: null as null | Record<string, unknown>,
        panoHeights: { mode: 'auto', report: '', singles: true } as { mode: 'auto' | 'off'; report: string; singles: boolean },
        // Id of the city fetch task whose result filled osmCityData; /api/cities/raster
        // takes it instead of the geometry. Null when osmCityData did not come from a task.
        osmCityTaskId: null as string | null,
        cityRasterSourceCanvas: null as HTMLCanvasElement | null,
        compositeDemSourceCanvas: null as HTMLCanvasElement | null,
        finalHeightSourceCanvas: null as HTMLCanvasElement | null,
        finalHeightStatus: '' as string,
        compositeCityRaster: null as unknown,
        satImgSourceCanvas: null as HTMLCanvasElement | null,
        _satImgRawCanvas: null as HTMLCanvasElement | null,
        _satImgBbox: null as BBox | null,

        // ── City building edits ───────────────────────────────────────────────
        // Buildings-panel height overrides, keyed by index into
        // osmCityData.buildings.features; sent with the City Model build as
        // layer_data. Reset whenever a new building set loads.
        cityHeightOverrides: {} as Record<number, number>,
        // Landmark overrides of the selected region, keyed by OSM id ("way/123"):
        // {kind: 'osm'|'ndsm'|'mesh', ...}. Loaded from / saved to
        // /api/regions/{name}/landmarks by the Landmarks panel; sent with the City
        // Model build as landmark_overrides (F-LANDMARK §3/§5).
        cityLandmarkOverrides: {} as Record<string, Record<string, unknown>>,

        // ── F-UX batch 2 ──────────────────────────────────────────────────────
        // Background city fetch status (city-fetch.js / CityFetchProgress.vue):
        // {task_id, status, layers: [{name, state}], mirror, elapsed_s, ...}.
        cityFetch: null as Record<string, unknown> | null,
        // `source_resolution` of the last DEM response (DemSamplingInfo.vue).
        demSampling: null as Record<string, unknown> | null,
        // Named landmarks near the region box edge (EdgeLandmarkWarnings.vue):
        // {key, loading, error, landmarks: [{name, message, lat, lon, ...}]}.
        edgeLandmarks: null as Record<string, unknown> | null,
        // Puzzle cut positions dragged in the Extrude preview (puzzle-cuts.js,
        // model-viewer.js), in mm from the model's west / south edge; `key`
        // is the grid + size they belong to. null = even split.
        puzzleEdges: null as { cols: number[]; rows: number[]; key: string } | null,
        // Puzzle cut lines in the Extrude preview: hidden, shown, or shown and
        // draggable ('edit'). ModelContainer.vue sets it; model-viewer.js reads it.
        cutView: 'hidden' as 'hidden' | 'show' | 'edit',

        // F-CUT: the region's named cuts, {active: id|null, items: [{id, name, shape}]}; saved in the
        // region settings group `cuts` (modules/export/cut-state.js). null active = whole region.
        cuts: { active: null, items: [] } as { active: string | null; items: Array<{ id: string; name: string; shape: Record<string, unknown> }> },

        // ── 3D viewer ─────────────────────────────────────────────────────────
        // Extrude preview lifecycle, set by model-viewer.js:previewModelIn3D;
        // ModelContainer.vue words its empty state from it.
        modelPreviewState: 'idle' as 'idle' | 'building' | 'ready' | 'error',
        generatedModelData: null as unknown,
        terrainMesh: null as unknown,
        // 3D view, Colours = Satellite image: also drape the image on buildings (roofs).
        // ModelContainer.vue's switch sets it; model-viewer.js reads it. On by default
        // (user, 2026-12-12: "draw the satellite on top of the buildings").
        viewerSatRoofs: true,

        // ── UI state ──────────────────────────────────────────────────────────
        activeView: 'map' as 'map' | 'dem' | 'model' | 'benchmark' | 'heights' | 'photo' | 'plate',
        sidebarMode: 'expanded' as 'expanded' | 'normal' | 'hidden',

        // ── Callbacks registered by modules (non-reactive) ────────────────────
        // These are stored with markRaw to prevent Vue from making them reactive.
        _updateWorkflowStepper: null as (() => void) | null,
        _applyCurveSettings: null as ((...args: unknown[]) => void) | null,
        haversineDiagKm: null as ((...args: unknown[]) => number) | null,
    }),
});

// Type export for use in components / composables
export type AppStore = ReturnType<typeof useAppStore>;
