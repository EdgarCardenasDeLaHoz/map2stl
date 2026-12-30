"""Dropping trails that run through town or along roads."""

from __future__ import annotations

import json

import numpy as np
import shapely
import shapely.geometry

from city2stl.citymodel.terrain import Terrain

TRAIL_BUILT_UP_M = 60.0   # built-up area: within this of a building
TRAIL_ROAD_M = 6.0        # "along a road": within this of a road centreline
TRAIL_MAX_SHARE = 0.5     # a trail with more of its length in town / on roads is dropped
TRAIL_SAMPLE_M = 5.0      # spacing of the points the shares are measured at


def filter_trails(features: list[dict], terrain: Terrain,
                  buildings: list[dict] | None = None,
                  roads: list[dict] | None = None) -> tuple[list[dict], dict]:
    """Trail features that are hiking trails, not town footpaths.

    ``geo2stl.trails`` already fetches only paths, tracks and signposted
    footways; a path through town is still a footpath beside the streets. A
    feature is dropped when more than ``TRAIL_MAX_SHARE`` of its length lies in
    the built-up area (within ``TRAIL_BUILT_UP_M`` of a building: a 120 m gap
    between houses is still town) or along the road network (within
    ``TRAIL_ROAD_M`` of a road centreline). Shares are measured at points every
    ``TRAIL_SAMPLE_M`` along each line; the built-up area is a distance
    transform of the buildings rasterised on the DEM grid. Areal features pass.

    Returns (kept features, ``{"trails_kept", "trails_dropped",
    "trails_in_town", "trails_along_roads"}``).
    """
    stats = {"trails_kept": len(features), "trails_dropped": 0,
             "trails_in_town": 0, "trails_along_roads": 0}
    feats = [f for f in features if f.get("geometry")]
    if not feats or not (buildings or roads):
        return features, stats
    geoms = terrain.project(shapely.from_geojson([json.dumps(f["geometry"]) for f in feats],
                                                 on_invalid="ignore"))
    tid = shapely.get_type_id(geoms)
    lines = np.flatnonzero((tid == 1) | (tid == 5))
    if not len(lines):
        return features, stats
    step = float(terrain.m_to_mm(TRAIL_SAMPLE_M))
    length = shapely.length(geoms[lines])
    n = np.maximum(2, np.ceil(length / step).astype(int) + 1)
    owner = np.repeat(np.arange(len(lines)), n)
    start = np.repeat(np.cumsum(n) - n, n)
    frac = (np.arange(len(owner)) - start) / (n[owner] - 1)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(geoms[lines][owner], frac,
                                                                normalized=True))
    in_town = np.zeros(len(lines))
    if buildings:
        from scipy.ndimage import distance_transform_edt

        bg = terrain.project(shapely.from_geojson(
            [json.dumps(f["geometry"]) for f in buildings if f.get("geometry")], on_invalid="ignore"))
        bg = bg[~shapely.is_missing(bg) & ~shapely.is_empty(bg)]
        h, w = terrain.z.shape
        sp = terrain.scale.mm_per_px
        if len(bg):
            # Cells whose centre is inside a building, plus the cell of each vertex
            # (footprints smaller than a cell).
            mask = np.zeros(h * w, bool)
            mask[terrain.cells_inside(bg)[1]] = True
            vx = shapely.get_coordinates(bg)
            mask[np.clip(np.round((h - 1) - vx[:, 1] / sp).astype(int), 0, h - 1) * w
                 + np.clip(np.round(vx[:, 0] / sp).astype(int), 0, w - 1)] = True
            mask = mask.reshape(h, w)
            dist_px = distance_transform_edt(~mask)
            built = dist_px * terrain.scale.m_per_px <= TRAIL_BUILT_UP_M
            col = np.clip(np.round(xy[:, 0] / sp).astype(int), 0, w - 1)
            row = np.clip(np.round((h - 1) - xy[:, 1] / sp).astype(int), 0, h - 1)
            in_town = np.bincount(owner, built[row, col], len(lines)) / n
    on_road = np.zeros(len(lines))
    if roads:
        rg = terrain.project(shapely.from_geojson(
            [json.dumps(f["geometry"]) for f in roads if f.get("geometry")], on_invalid="ignore"))
        rg = rg[~shapely.is_missing(rg) & ~shapely.is_empty(rg)]
        if len(rg):
            pi, _ = shapely.STRtree(rg).query(shapely.points(xy), predicate="dwithin",
                                              distance=float(terrain.m_to_mm(TRAIL_ROAD_M)))
            near = np.zeros(len(xy))
            near[np.unique(pi)] = 1.0
            on_road = np.bincount(owner, near, len(lines)) / n
    town, road = in_town > TRAIL_MAX_SHARE, on_road > TRAIL_MAX_SHARE
    drop = np.zeros(len(feats), bool)
    drop[lines[town | road]] = True
    stats.update(trails_kept=len(feats) - int(drop.sum()), trails_dropped=int(drop.sum()),
                 trails_in_town=int(town.sum()), trails_along_roads=int((road & ~town).sum()))
    return [f for f, d in zip(feats, drop, strict=True) if not d], stats
