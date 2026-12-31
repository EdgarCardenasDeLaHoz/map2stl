"""core/dem/projection_preview.py - one projection of Edit's DEM as a hillshaded PNG (F-PROJCOMPARE).

``render_preview`` reprojects the cached raw DEM through ``geo2stl.projections.project_coordinates``
(the print's real geometry), shades it, and measures the projection's distortion over the box
(``geo2stl.proj.distortion``). Results are kept in a small LRU so reopening the compare view, or
a second client, costs nothing. Nothing here fetches: the caller hands in the cached grid.
"""

from __future__ import annotations

import io
import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np
from PIL import Image

from geo2stl.geo import NSEW
from geo2stl.proj._base import ProjectionType
from geo2stl.proj.distortion import Distortion, distortion
from geo2stl.projections import project_coordinates

#: Hillshade light (degrees), as in the approved mockup.
AZIMUTH_DEG = 315.0
ALTITUDE_DEG = 45.0
#: Relief is drawn as if the full elevation range stood this fraction of the image width tall.
RELIEF_FRACTION = 0.25
#: Elevation (m) at which the land colour ramp reaches its top.
RAMP_TOP_M = 3500.0
_CACHE_MAX = 96

_LAND_LOW = np.array([120, 135, 100], dtype=float)
_LAND_HIGH = np.array([225, 215, 200], dtype=float)
_WATER = np.array([55, 85, 120], dtype=float)


@dataclass(frozen=True)
class Preview:
    """A rendered projection: the PNG and the numbers shown beside it."""

    png: bytes
    scale_error_max: float
    area_error_max: float
    print_width_mm: float
    print_height_mm: float
    aspect: float


_cache: OrderedDict[tuple, Preview] = OrderedDict()
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _hillshade(z: np.ndarray, z_lo: float, z_hi: float) -> np.ndarray:
    """0..1 shading of *z* with NaN cells treated as flat; relief scaled to the image width."""
    nan = np.isnan(z)
    span = (z_hi - z_lo) or 1.0
    height_px = (np.where(nan, z_lo, z) - z_lo) / span * (z.shape[1] * RELIEF_FRACTION)
    gy, gx = np.gradient(height_px)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = np.radians(AZIMUTH_DEG), np.radians(ALTITUDE_DEG)
    shade = np.sin(alt) * np.cos(slope) + np.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(shade, 0.0, 1.0)


def _colour(z: np.ndarray, shade: np.ndarray) -> np.ndarray:
    nan = np.isnan(z)
    zz = np.where(nan, 0.0, z)
    t = np.clip(zz / RAMP_TOP_M, 0.0, 1.0)[..., None]
    base = np.where((zz > 0)[..., None], _LAND_LOW * (1 - t) + _LAND_HIGH * t, _WATER)
    rgb = np.clip(base * (0.35 + 0.9 * shade[..., None]), 0, 255).astype(np.uint8)
    alpha = np.where(nan, 0, 255).astype(np.uint8)
    return np.dstack([rgb, alpha])


def render_preview(dem: np.ndarray, bbox: NSEW, projection: ProjectionType, current_projection: ProjectionType,
                   current_print_width_mm: float, width_px: int, cache_key: str | None = None,
                   maintain_dimensions: bool = False) -> Preview:
    """Render *dem* (the raw lat/lon grid Edit loaded) in *projection*.

    ``width_px`` is the longest side of the image. ``current_print_width_mm`` is the printed width of
    the *current* projection; every other projection is sized by its projected extent against
    it, so printed sizes are comparable. ``maintain_dimensions`` is the region's saved flag. ``cache_key`` (the DEM's cache key) enables the LRU.
    """
    key = (cache_key, projection, current_projection, int(width_px), round(current_print_width_mm, 3), bool(maintain_dimensions)) \
        if cache_key else None
    if key is not None:
        with _lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                return hit

    grid = np.asarray(dem, dtype=np.float32)
    out, _meta = project_coordinates(grid, bbox, projection=projection, maintain_dimensions=maintain_dimensions,
                                     fill_value=np.nan, clip_nans=False, target_dim=width_px)
    z_lo, z_hi = float(np.nanmin(grid)), float(np.nanmax(grid))
    rgba = _colour(out, _hillshade(out, z_lo, z_hi))
    buf = io.BytesIO()
    Image.fromarray(rgba, 'RGBA').save(buf, format='PNG', optimize=False)

    dist: Distortion = distortion(bbox, projection)
    current = dist if projection == current_projection else distortion(bbox, current_projection)
    mm_per_unit = current_print_width_mm / current.width if current.width else 0.0
    result = Preview(
        png=buf.getvalue(),
        scale_error_max=dist.scale_error_max,
        area_error_max=dist.area_error_max,
        print_width_mm=dist.width * mm_per_unit,
        print_height_mm=dist.height * mm_per_unit,
        aspect=dist.aspect,
    )
    if key is not None:
        with _lock:
            _cache[key] = result
            while len(_cache) > _CACHE_MAX:
                _cache.popitem(last=False)
    return result
