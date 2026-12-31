// ─── Domain types ────────────────────────────────────────────────────────────

// API shapes come from the generated schema (`npm run gen:api`); client-only fields are added here.
import type { components } from '../api/schema';

type Schemas = components['schemas'];

export type BBox = Pick<Schemas['Region'], 'north' | 'south' | 'east' | 'west'>;

/** One row of GET /api/regions. `id` and `dim` are not sent today; callers may still carry them. */
export type Region = Schemas['Region'] & { id?: number; dim?: number };

/** GET /api/regions/printed (app/server/core/storage/printed_models.py). */
export type PrintedFile = Schemas['PrintedFile'];
export type PrintedModels = Schemas['PrintedModels'];

export interface DemData {
    values: Float32Array | number[];
    width: number;
    height: number;
    min: number;
    max: number;
    bbox: BBox;
}

export interface WaterMaskData {
    [key: string]: unknown;
}

export interface LayerBboxes {
    dem: BBox | null;
    water: BBox | null;
    landCover: BBox | null;
}

export type LayerState = 'empty' | 'loading' | 'loaded' | 'error';

export interface LayerStatus {
    dem: LayerState;
    water: LayerState;
    landCover: LayerState;
    /** Rivers & lakes preview (water-hydrology-combined.js). */
    waterHydrology?: LayerState;
    /** The composite's river carve request (composite-dem.js::_fetchHydro). */
    riverCarve?: LayerState;
    /** Other layers set their own key through window.setLayerStatus. */
    [layer: string]: LayerState | undefined;
}

export interface DemParams {
    dim: number;
    depthScale: number;
    waterScale: number;
    subtractWater: boolean;
    satScale: number;
    height: number;
    base: number;
}

export interface LandCoverClass {
    name: string;
    color: [number, number, number];
    elevation: number;
}

export type LandCoverConfig = Record<number, LandCoverClass>;

export interface CurvePoint {
    x: number;
    y: number;
}

export interface OsmCityData {
    buildings?: GeoJSON.FeatureCollection;
    roads?: GeoJSON.FeatureCollection;
    waterways?: GeoJSON.FeatureCollection;
    walls?: GeoJSON.FeatureCollection;
}
