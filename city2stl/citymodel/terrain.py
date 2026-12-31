"""The terrain: georeferenced DEM, its TIN and solid."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
import shapely.geometry
from numpy2stl.core.heightfield import tin_solid
from numpy2stl.processing.decimate import heightfield_tin
from rasterio.features import rasterize
from rasterio.transform import Affine
from scipy.ndimage import map_coordinates, median_filter
from shapely.geometry import Polygon, box

from city2stl import model_cache
from city2stl.citymodel.scale import (
    PAD_MAX_DROP_MM,
    SOURCE_VERTICAL_STEP_M,
    TERRAIN_MAX_ERROR_MM,
    Mesh,
    ModelScale,
)
from geo2stl.perf import perf_step


@dataclass
class Terrain:
    """The terrain heightfield in model millimetres, plus the lon/lat -> mm mapping.

    DEM pixel (row i, col j) is the point x = j*s, y = (H-1-i)*s (north up).
    """

    z: np.ndarray            # (H, W) top surface in mm, row 0 = north
    bbox: dict
    scale: ModelScale
    rect: Polygon = field(init=False)
    tin_xy: np.ndarray | None = None   # adaptive terrain vertices (mm), set by terrain_solid
    # Level pads (F-PLINTH): the heightfield before :func:`level_pads`, and its one-layer
    # minimum drop. Set, :meth:`seats` puts a padded building on its own lowest ground.
    unpadded: np.ndarray | None = None
    pad_min_mm: float = 0.0

    def __post_init__(self) -> None:
        h, w = self.z.shape
        s = self.scale.mm_per_px
        self.rect = box(0.0, 0.0, (w - 1) * s, (h - 1) * s)

    def _lonlat_affine(self) -> tuple[np.ndarray, np.ndarray]:
        """(scale, offset): model mm = lon/lat * scale + offset."""
        h, w = self.z.shape
        s = self.scale.mm_per_px
        n, so, e, wst = (self.bbox[k] for k in ("north", "south", "east", "west"))
        fx, fy = w / (e - wst) * s, h / (n - so) * s
        return np.array([fx, fy]), np.array([-wst * fx - 0.5 * s, (h - 0.5) * s - n * fy])

    def project(self, geoms: np.ndarray) -> np.ndarray:
        """lon/lat geometries -> model mm (vectorised)."""
        k, off = self._lonlat_affine()
        return shapely.transform(geoms, lambda c: c * k + off)

    def unproject_xy(self, xy_mm: np.ndarray) -> np.ndarray:
        """Model mm points (N, 2) -> lon/lat (N, 2); the inverse of :meth:`project`."""
        k, off = self._lonlat_affine()
        return (np.asarray(xy_mm, dtype=np.float64) - off) / k

    @property
    def mm_per_m(self) -> float:
        """Horizontal model mm per ground metre."""
        return self.scale.mm_per_px / self.scale.m_per_px

    def m_to_mm(self, metres):
        return np.asarray(metres) / self.scale.m_per_px * self.scale.mm_per_px

    def sample(self, x_mm, y_mm) -> np.ndarray:
        """Bilinear terrain height (mm) at model coordinates."""
        h, _ = self.z.shape
        s = self.scale.mm_per_px
        return map_coordinates(self.z, [(h - 1) - np.asarray(y_mm) / s, np.asarray(x_mm) / s],
                               order=1, mode="nearest")

    def seats(self, polys: Sequence[Polygon], hi: np.ndarray) -> np.ndarray:
        """The ground each footprint's top is measured from: ``hi`` (the highest ground
        under it), except for a building :func:`level_pads` gave a pad, which stands on
        the lowest ground under it on the unpadded terrain. The pad keeps the terrain at
        or below that level under the whole footprint, so the wall shows its full height
        on the downhill side and the top is that level + height."""
        if self.unpadded is None or not len(polys):
            return hi
        lo0, hi0 = Terrain(self.unpadded, self.bbox, self.scale).ranges_under(polys)
        drop = hi0 - lo0
        padded = np.isfinite(drop) & (drop >= self.pad_min_mm) & (drop <= PAD_MAX_DROP_MM)
        return np.where(padded, np.maximum(lo0, hi), hi)

    def ranges_under(self, polys: Sequence[Polygon]) -> tuple[np.ndarray, np.ndarray]:
        """Per footprint (min, max) terrain height: its vertices plus the DEM cells inside."""
        n = len(polys)
        lo, hi = np.full(n, np.inf), np.full(n, -np.inf)
        if not n:
            return lo, hi
        arr = np.asarray(polys, dtype=object)
        coords, idx = shapely.get_coordinates(arr, return_index=True)
        zv = self.sample(coords[:, 0], coords[:, 1])
        np.minimum.at(lo, idx, zv)
        np.maximum.at(hi, idx, zv)
        k, cells = self.cells_inside(arr)
        zc = self.z.ravel()[cells]
        np.minimum.at(lo, k, zc)
        np.maximum.at(hi, k, zc)
        return lo, hi

    def cells_inside(self, polys: np.ndarray, max_cells: int = 20_000_000
                     ) -> tuple[np.ndarray, np.ndarray]:
        """(polygon index, flat DEM index) of every DEM cell whose centre lies inside
        each polygon (what ``rasterize`` burns, but overlapping polygons each keep
        their cells). One vectorised point-in-polygon test over the candidate cells
        of every bounding box: rasterio's rasterize converted each of 25k footprints
        through ``__geo_interface__`` (8 s for Granada). Bounding boxes adding up to
        more than ``max_cells`` cells fall back to rasterize (largest wins overlaps).
        """
        h, w = self.z.shape
        s = self.scale.mm_per_px
        b = shapely.bounds(polys)
        ok = np.isfinite(b).all(axis=1)
        j0 = np.clip(np.ceil(b[:, 0] / s), 0, w)
        j1 = np.clip(np.floor(b[:, 2] / s), -1, w - 1)
        i0 = np.clip(np.ceil((h - 1) - b[:, 3] / s), 0, h)      # rows grow southwards
        i1 = np.clip(np.floor((h - 1) - b[:, 1] / s), -1, h - 1)
        nj = np.where(ok, np.maximum(j1 - j0 + 1, 0), 0).astype(np.int64)
        ni = np.where(ok, np.maximum(i1 - i0 + 1, 0), 0).astype(np.int64)
        cnt = nj * ni
        total = int(cnt.sum())
        if total > max_cells:
            labels = rasterize(((p, k + 1) for k, p in enumerate(polys)), out_shape=(h, w),
                               transform=Affine(s, 0, -0.5 * s, 0, -s, (h - 0.5) * s),
                               fill=0, dtype="int32").ravel()
            cells = np.flatnonzero(labels)
            return labels[cells] - 1, cells
        if not total:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        k = np.repeat(np.arange(len(polys)), cnt)
        r = np.arange(total) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        row = i0[k].astype(np.int64) + r // nj[k]
        col = j0[k].astype(np.int64) + r % nj[k]
        # Prepared, a polygon answers each point from its own index instead of walking
        # every edge: Cartagena's coastline / wetland polygons took 10 s, now < 0.1 s.
        shapely.prepare(polys)
        inside = shapely.contains_xy(polys[k], col * s, ((h - 1) - row) * s)
        return k[inside], (row * w + col)[inside]


def prepare_dem(dem_m: np.ndarray, median_size: int = 3) -> np.ndarray:
    """Fill NaNs with the lowest real elevation and median-filter away upsampling blocks."""
    dem = np.asarray(dem_m, dtype=np.float64).copy()
    bad = ~np.isfinite(dem)
    if bad.all():
        raise ValueError("DEM contains no finite elevation values")
    if bad.any():
        dem[bad] = np.nanmin(np.where(bad, np.nan, dem))
    if median_size and median_size > 1:
        dem = median_filter(dem, size=median_size, mode="nearest")
    return dem


def terrain_tin(z: np.ndarray, max_error: float = TERRAIN_MAX_ERROR_MM,
                seed_step: int = 8, max_iter: int = 80) -> tuple[np.ndarray, np.ndarray]:
    """Adaptive terrain triangulation within ``max_error`` mm at every pixel.

    See ``numpy2stl.processing.decimate.heightfield_tin``. Returns (pixel indices
    into z.ravel(), triangles over those indices).
    """
    return heightfield_tin(z, max_error, seed_step=seed_step, max_iter=max_iter)


def terrain_solid(terrain: Terrain, max_error: float = TERRAIN_MAX_ERROR_MM,
                  cache: bool = False) -> Mesh:
    """Watertight terrain block: adaptive top surface, side walls, flat bottom at z = 0.

    ``cache``: read / write the solid in the ``city_terrain`` disk cache, keyed by
    the heightfield's bytes, ``max_error`` and ``mm_per_px`` (city2stl.model_cache).
    """

    with perf_step("terrain_solid", shape=terrain.z.shape, cache=cache) as info:
        key = model_cache.terrain_key(terrain.z, max_error, terrain.scale.mm_per_px)
        hit = model_cache.read_mesh(model_cache.NS_TERRAIN, key) if cache else None
        if cache and hit is None and model_cache.wait_for(key):
            # a background warm-up was building this very solid: take its result
            hit = model_cache.read_mesh(model_cache.NS_TERRAIN, key)
        if hit is not None:
            v, f, _ = hit
            info["cache"] = "hit"
        else:
            v, f = tin_solid(terrain.z, max_error, mm_per_px=terrain.scale.mm_per_px)
            if cache:
                model_cache.write_mesh(model_cache.NS_TERRAIN, key, v, f)
    terrain.tin_xy = v[: len(v) // 2, :2]
    return v, f


def terrain_tolerance(scale: ModelScale) -> float:
    """The terrain mesh tolerance :func:`build_on_terrain` uses by default (mm)."""
    return max(TERRAIN_MAX_ERROR_MM, 0.5 * SOURCE_VERTICAL_STEP_M * scale.z_mm_per_m)
