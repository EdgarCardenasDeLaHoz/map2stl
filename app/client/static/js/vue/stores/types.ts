// ─── Domain types ────────────────────────────────────────────────────────────

export interface BBox {
    north: number;
    south: number;
    east: number;
    west: number;
}

export interface Region {
    id?: number;
    name: string;
    label?: string;
    north: number;
    south: number;
    east: number;
    west: number;
    dim?: number;
    notes?: string;
    description?: string | null;
    /** Region tags (app/server/core/storage/region_tags.py); tags_auto were found automatically,
     *  tags_removed are auto tags the user removed (kept off on the next scan). */
    tags?: string[] | null;
    tags_auto?: string[] | null;
    tags_removed?: string[] | null;
}

/** GET /api/regions/printed (app/server/core/storage/printed_models.py). */
export interface PrintedFile { name: string; kind: string; mtime: number; size_mm: number[] | null }
export interface PrintedModels {
    status: 'scanning' | 'done';
    regions: Record<string, { files: PrintedFile[]; primary: string }>;
    unmatched: string[];
}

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
