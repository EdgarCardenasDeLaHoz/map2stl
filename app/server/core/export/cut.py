"""
core/export/cut.py - F-CUT: export one rectangle of a region, at the region's scale.

A cut is a named rectangle inside the region's bbox. ``ExportContext.from_request``
(core/export/export_params.py) crops the region's grid to it, so every terrain, puzzle,
preview and city export builds only that piece. Wire format (request body, top level)::

    "cut": {"id": str, "name": str,
            "shape": {"type": "rect", "north": f, "south": f, "east": f, "west": f}}

Absent / null means the whole region. ``shape.type`` is typed so polygons can follow.

Scale rule (user, 2026-12-11): a cut is exactly that piece of the whole-region print, the
same millimetres per metre, not refitted to the max size. Cropping the grid keeps the pixel
pitch, so the request's ``mm_per_pixel`` already gives that; :func:`cut_size` only corrects
the small drift ``GeoGrid.m_per_px`` shows when the cropped bbox's centre latitude moves
(it is the one function terrain and city share).

Projected grids: with ``dem.projection`` other than ``none`` the grid is not a linear map of
lon/lat, so a lat/lon rectangle is not a grid rectangle. :func:`crop_grid` then projects a
lon raster and a lat raster through the same ``project_grid`` call the DEM took and keeps the
bounding rows/columns of the cells whose centre lies inside the cut. If the probe does not
reproduce the grid's shape (edited / composite grids of unknown projection) it falls back to
the linear mapping. The new bbox is the kept fraction of the old one, the way
``export_params._crop_wings`` does it, so ``GeoGrid`` and vector features stay on the grid.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import numpy as np

from app.server.core.dem.dem_cache import normalize_dem_settings
from geo2stl.geo import GeoGrid

logger = logging.getLogger(__name__)

#: A cut must span at least this many grid cells on each side.
MIN_CELLS = 4
#: How far outside the region a cut may poke before it is refused (fraction of the span);
#: within it the cut is clipped to the bbox.
EDGE_TOLERANCE = 0.002

_KEYS = ("north", "south", "east", "west")


@dataclass(frozen=True)
class Cut:
    """A validated rectangular cut, already clipped to the region's bbox."""

    id: str
    name: str
    north: float
    south: float
    east: float
    west: float

    @property
    def bbox(self) -> dict:
        return {"north": self.north, "south": self.south, "east": self.east, "west": self.west}

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "shape": {"type": "rect", **self.bbox}}


def _bbox_of(box) -> dict | None:
    if isinstance(box, dict) and all(box.get(k) is not None for k in _KEYS):
        return {k: float(box[k]) for k in _KEYS}
    return None


def parse_cut(data: dict, region_bbox: dict | None = None) -> Cut | None:
    """The request's ``cut`` as a :class:`Cut`, or None for the whole region.

    ``region_bbox`` (default ``data["bbox"]``) is the whole region. The rectangle must be
    well formed and inside it (within :data:`EDGE_TOLERANCE` of the span); it is clipped to
    it. Raises ``ValueError`` with a message fit to show the user.
    """
    raw = data.get("cut") if isinstance(data, dict) else None
    if not raw:
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("shape"), dict):
        raise ValueError("The cut is malformed: expected {id, name, shape}.")
    shape = raw["shape"]
    if shape.get("type") != "rect":
        raise ValueError(f"Only rectangular cuts are supported (got {shape.get('type')!r}).")
    try:
        box = {k: float(shape[k]) for k in _KEYS}
    except (KeyError, TypeError, ValueError):
        raise ValueError("The cut needs numeric north, south, east and west.") from None
    if not all(np.isfinite(v) for v in box.values()):
        raise ValueError("The cut has a coordinate that is not a number.")
    if box["north"] <= box["south"] or box["east"] <= box["west"]:
        raise ValueError("The cut is empty: north must be above south and east right of west.")
    region = _bbox_of(region_bbox if region_bbox is not None else data.get("bbox"))
    if region is None:
        raise ValueError("A cut needs the region's bbox to sit inside.")
    tol_lat = max(1e-9, (region["north"] - region["south"]) * EDGE_TOLERANCE)
    tol_lon = max(1e-9, (region["east"] - region["west"]) * EDGE_TOLERANCE)
    if (box["north"] > region["north"] + tol_lat or box["south"] < region["south"] - tol_lat
            or box["east"] > region["east"] + tol_lon or box["west"] < region["west"] - tol_lon):
        raise ValueError("The cut reaches outside the region. Draw it inside the region's box.")
    box = {"north": min(box["north"], region["north"]), "south": max(box["south"], region["south"]),
           "east": min(box["east"], region["east"]), "west": max(box["west"], region["west"])}
    if box["north"] <= box["south"] or box["east"] <= box["west"]:
        raise ValueError("The cut does not overlap the region.")
    name = str(raw.get("name") or "cut").strip() or "cut"
    return Cut(str(raw.get("id") or name), name[:80], **box)


def cut_filename(name: str, cut: Cut | None) -> str:
    """``<Region>_<Cut>`` when a cut is active (cut name reduced to ``[A-Za-z0-9_-]``)."""
    if cut is None:
        return name
    part = re.sub(r"[^A-Za-z0-9]+", "_", cut.name).strip("_")
    return f"{name}_{part}" if part else name


def _linear_range(n: int, lo_frac: float, hi_frac: float) -> tuple[int, int]:
    """Cells ``[i0, i1)`` of ``n`` that overlap the fraction range, snapped outward."""
    i0 = int(np.floor(lo_frac * n + 1e-6))
    i1 = int(np.ceil(hi_frac * n - 1e-6))
    return max(0, i0), min(n, max(i1, i0 + 1))


def _projected_range(height: int, width: int, region: dict, cut: Cut,
                     dem_settings: dict) -> tuple[int, int, int, int] | None:
    """Bounding rows / cols of the cells whose centre is inside the cut, through the
    projection the DEM took. None when the probe cannot reproduce the grid's shape."""
    from geo2stl.projections import project_grid  # lazy: patched test_cities.py

    norm = normalize_dem_settings(dem_settings)
    n, s, e, w = (region[k] for k in _KEYS)
    lat0 = np.linspace(n, s, height)[:, None] - s
    lon0 = np.linspace(w, e, width)[None, :] - w
    probes = []
    for rel, origin in ((np.broadcast_to(lat0, (height, width)), s),
                        (np.broadcast_to(lon0, (height, width)), w)):
        try:
            out = project_grid(np.ascontiguousarray(rel, dtype=np.float32), n, s, e, w,
                               dem_settings.get("projection") or "none",
                               bool(dem_settings.get("clip_valid_region", True)),
                               categorical=False,
                               maintain_dimensions=norm["maintain_dimensions"],
                               target_dim=max(height, width))
        except Exception as exc:   # an exotic projection must not fail the export  # noqa: BLE001 reason: advisory probe; None makes the caller fall back to the uncropped region
            logger.warning("Cut probe through %s failed: %s", dem_settings.get("projection"), exc)
            return None
        if out.shape != (height, width):
            return None
        probes.append(out.astype(np.float64) + origin)
    lat, lon = probes
    inside = ((lat <= cut.north) & (lat >= cut.south) & (lon <= cut.east) & (lon >= cut.west))
    rows, cols = np.where(inside.any(axis=1))[0], np.where(inside.any(axis=0))[0]
    if not rows.size or not cols.size:
        return 0, 0, 0, 0
    return int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1


def crop_grid(dem_values, height: int, width: int, region_bbox: dict, cut: Cut,
              dem_settings: dict | None = None, water: dict | None = None, carve_m=None):
    """Crop the region's grid to the cut. Returns ``(dem_values, height, width, bbox, carve_m)``.

    ``dem_values`` is the flat row-major grid (row 0 north). Every array on the grid
    (``water["still"]``, ``water["lake_carve"]``, ``carve_m``) is cropped alike, and the
    new ``bbox`` is the kept fraction of rows / columns of ``region_bbox`` (plate carree,
    as ``GeoGrid`` reads it). Raises ``ValueError`` when the cut is under
    :data:`MIN_CELLS` cells on a side.
    """
    dem_settings = dem_settings or {}
    region = _bbox_of(region_bbox)
    if region is None or not height or not width or len(dem_values) != height * width:
        raise ValueError("A cut needs the region's bbox and a grid to cut from.")
    rng = None
    if (dem_settings.get("projection") or "none") != "none":
        rng = _projected_range(height, width, region, cut, dem_settings)
    if rng is None:
        dlat, dlon = region["north"] - region["south"], region["east"] - region["west"]
        r0, r1 = _linear_range(height, (region["north"] - cut.north) / dlat,
                               (region["north"] - cut.south) / dlat)
        c0, c1 = _linear_range(width, (cut.west - region["west"]) / dlon,
                               (cut.east - region["west"]) / dlon)
    else:
        r0, r1, c0, c1 = rng
    if r1 - r0 < MIN_CELLS or c1 - c0 < MIN_CELLS:
        raise ValueError(
            f"The cut is too small: it covers {c1 - c0} x {r1 - r0} grid cells and needs at "
            f"least {MIN_CELLS} x {MIN_CELLS}. Draw a bigger area or raise the DEM resolution.")
    grid = np.asarray(dem_values, dtype=np.float64).reshape(height, width)
    if water is not None:
        for key in ("still", "lake_carve"):
            arr = water.get(key)
            if arr is not None and np.shape(arr) == (height, width):
                water[key] = np.asarray(arr)[r0:r1, c0:c1]
    if carve_m is not None and np.shape(carve_m) == (height, width):
        carve_m = np.asarray(carve_m)[r0:r1, c0:c1]
    dlon = (region["east"] - region["west"]) / width
    dlat = (region["north"] - region["south"]) / height
    bbox = {"west": region["west"] + c0 * dlon, "east": region["west"] + c1 * dlon,
            "north": region["north"] - r0 * dlat, "south": region["north"] - r1 * dlat}
    logger.info("Cut %r: %dx%d -> %dx%d", cut.name, width, height, c1 - c0, r1 - r0)
    return grid[r0:r1, c0:c1].ravel().tolist(), r1 - r0, c1 - c0, bbox, carve_m


def cut_size(mm_per_pixel: float, region_bbox: dict, region_shape: tuple[int, int],
             cut_bbox: dict, cut_shape: tuple[int, int]) -> float:
    """``mm_per_pixel`` for the cropped grid that keeps the region's millimetres per metre.

    Cropping keeps the pixel pitch, so this is ``mm_per_pixel`` times the ratio of the
    region's and the cut's ground metres per pixel (``GeoGrid.m_per_px``, the figure the
    model scale is built from). The ratio is 1 up to the cos(lat) change between the two
    bbox centres; it exists so terrain and city meshes never drift from the whole-region
    print. (The cut's share of the long side, ``cut_cells / region_cells``, cancels:
    the cut has that share of the cells and of the size.)
    """
    whole = GeoGrid(region_bbox, tuple(region_shape)).m_per_px
    part = GeoGrid(cut_bbox, tuple(cut_shape)).m_per_px
    return float(mm_per_pixel) * whole / part
