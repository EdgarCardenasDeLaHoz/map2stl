"""core/dem/landcover.py — ESA land cover refined to the request's grid.

Runs the two refinements of ``geo2stl.landcover_refine`` on an ESA class grid that is
already projected to the request's grid: satellite-guided edges (ESRI imagery, the same
fetch as ``/api/terrain/satellite``, tile disk-cached), then OpenStreetMap land-use
polygons (``city2stl.fetch.fetch_osm_landcover``, OSM-cached) on top. Called by
``app/server/routers/_terrain/layers.py::get_terrain_esa_land_cover``; blocking, run it in an executor.
"""

from __future__ import annotations

import base64
import logging
from io import BytesIO

import numpy as np

from city2stl.fetch import fetch_osm_landcover
from geo2stl.geo import bbox_diagonal_km, bbox_size_m
from geo2stl.landcover_refine import overlay_osm, rasterize_osm_landcover, refine_edges
from geo2stl.projections import project_rgb_image, source_dim

logger = logging.getLogger(__name__)

#: OSM polygons are drawn only on boxes up to this diagonal (km), the same limit as the
#: city layers (``app.server.core.city.city_data.CITY_LAYERS_MAX_DIAGONAL_KM``): beyond it the
#: Overpass query takes minutes and the polygons are finer than the grid anyway.
OSM_LANDCOVER_MAX_DIAGONAL_KM = 25.0


def _nearest_resize(a: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    if a.shape[:2] == tuple(shape):
        return a
    ys = np.minimum((np.arange(shape[0]) * a.shape[0]) // shape[0], a.shape[0] - 1)
    xs = np.minimum((np.arange(shape[1]) * a.shape[1]) // shape[1], a.shape[1] - 1)
    return a[ys][:, xs]


def _satellite_rgb(north, south, east, west, dim, projection, clip, maintain) -> np.ndarray:
    """The satellite image on the request's grid, as ``/api/terrain/satellite`` builds it."""
    from PIL import Image

    from geo2stl.sat2stl import (
        fetch_satellite_tiles,  # lazy: patched test_registration_align_edit.py
    )

    sdim = source_dim(dim, (north, south, east, west), projection, maintain)
    b64 = fetch_satellite_tiles(north, south, east, west, sdim, degree_grid=True)
    with Image.open(BytesIO(base64.b64decode(b64))) as im:
        arr = np.array(im.convert("RGB"))
    return project_rgb_image(arr, north, south, east, west, projection, clip, maintain, dim)


def _osm_grid(north, south, east, west, dim, projection, clip, maintain) -> np.ndarray:
    """OSM land-cover classes on the request's grid (0 = no polygon). Raises
    ``TimeoutError`` while the Overpass fetch is still running."""
    from geo2stl.projections import project_grid, source_shape  # lazy: patched test_cities.py

    fc = fetch_osm_landcover(north, south, east, west)
    shape = source_shape(dim, (north, south, east, west), projection, maintain)
    raw = rasterize_osm_landcover(fc, north, south, east, west, shape)
    return project_grid(raw.astype(np.float32), north, south, east, west, projection, clip,
                        categorical=True, maintain_dimensions=maintain, target_dim=dim)


def refine_land_cover(esa: np.ndarray, north: float, south: float, east: float, west: float,
                      *, dim: int, projection: str, clip_valid_region: bool,
                      maintain_dimensions: bool, source_m: float) -> tuple[np.ndarray, dict]:
    """``(classes, info)``: *esa* (projected class grid) with satellite-refined edges and
    OSM polygons drawn on. *source_m* is the ESA fetch's metres per pixel. Each step that
    cannot run (no imagery, Overpass slow, box too large) is skipped and named in
    ``info`` (``{"satellite_edges": ..., "osm": ...}``); the grid is then returned as far
    as it got. Never raises for a missing source."""
    args = (north, south, east, west, dim, projection, clip_valid_region, maintain_dimensions)
    grid = np.asarray(esa).astype(np.uint8)
    info: dict = {}

    longer_m = max(*bbox_size_m({"north": north, "south": south, "east": east, "west": west}), 1.0)
    pixel_m = longer_m / max(grid.shape)
    cell_px = float(source_m) / pixel_m
    try:
        rgb = _nearest_resize(_satellite_rgb(*args), grid.shape)
        grid, st = refine_edges(grid, rgb, cell_px)
        info["satellite_edges"] = st["skipped"] or f"{st['changed_px']} px changed"
    except Exception as exc:   # noqa: BLE001 reason: optional refinement; the skip and its cause are reported in info
        logger.warning("Land cover edge refinement skipped: %s", exc)
        info["satellite_edges"] = f"skipped: {exc}"

    diag = bbox_diagonal_km({"north": north, "south": south, "east": east, "west": west})
    if diag > OSM_LANDCOVER_MAX_DIAGONAL_KM:
        info["osm"] = (f"skipped: box is {diag:.0f} km across "
                       f"(OSM up to {OSM_LANDCOVER_MAX_DIAGONAL_KM:.0f} km)")
        return grid, info
    try:
        osm = _nearest_resize(_osm_grid(*args).astype(np.uint8), grid.shape)
        before = grid
        grid = overlay_osm(grid, osm)
        info["osm"] = f"{int((grid != before).sum())} px from OSM"
    except TimeoutError:
        info["osm"] = "pending: OSM is still loading; reload land cover in a minute"
    except Exception as exc:  # noqa: BLE001 reason: optional refinement; the skip and its cause are reported in info
        logger.warning("OSM land cover skipped: %s", exc)
        info["osm"] = f"skipped: {exc}"
    return grid, info
