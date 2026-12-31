"""
geo2stl/dem_h5.py - the local SRTM HDF5 tile store and its fallbacks.

Covers fetch_h5_dem, the fill of missing tiles (``_fetch_h5_with_fallback``,
``_h5_fill_source``, ``_FALLBACK_FAILED``) and fetch_esa_water_layer. Split out of
geo2stl/dem.py (F-SPLITFILES 14); ``geo2stl.dem`` re-exports the public names.
Tests patch ``_H5_*``, ``_FALLBACK_FAILED``, ``fetch_h5_dem`` and ``fetch_opentopo_dem``
here, where they are looked up.
"""

from __future__ import annotations

import logging
import math
from itertools import product as _product
from pathlib import Path

import numpy as np

from geo2stl import settings as _settings
from geo2stl.dem_sources import DEM_SOURCE_INFO
from geo2stl.opentopo import fetch_opentopo_dem
from geo2stl.projections import fit_grid

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config constants â€” inlined from app.server.config so this module can run
# outside the FastAPI server (notebooks, SDK, etc.).
# ---------------------------------------------------------------------------

# H5 SRTM tile store
#
# The default must stay in step with app/server/config.py:H5_SRTM_ROOT, which
# falls back to a project-relative path (Code/../strm_h5) when STRM_H5_ROOT is
# unset. This module previously read the env var alone, so with the var unset
# it resolved to None while config.py resolved to a file that exists. The
# server therefore advertised `h5_local` as available while every h5_local
# request silently fell through to the OpenTopography network path.
#
# geo2stl must not import from app.server (the dependency runs the other way),
# so the fallback is duplicated here rather than shared. Keep both in sync.
# dem_h5.py -> geo2stl -> map2stl -> Code -> "3D Maps"; strm_h5 sits beside Code.
_H5_SRTM_ROOT: str | None = _settings.current().h5_root or str(
    (Path(__file__).resolve().parents[3] / "strm_h5").resolve()
)
_H5_SRTM_FILE: Path | None = (
    Path(_H5_SRTM_ROOT) / "strm_data.h5" if _H5_SRTM_ROOT else None
)
_H5_SRTM_AVAILABLE: bool = bool(_H5_SRTM_FILE and _H5_SRTM_FILE.exists())


# ---------------------------------------------------------------------------
# h5_local: fill tiles missing from the store
# ---------------------------------------------------------------------------

#: (dataset, bbox) -> monotonic time of a failed OpenTopography fill. A failure is
#: not retried for this long: the API allows 50 calls a day and answers 401 when
#: they are used up, so a UI that re-requests a DEM must not burn one per request.
_FALLBACK_FAILED: dict[tuple, float] = {}
_FALLBACK_RETRY_S: float = 15 * 60


def _h5_fill_source(north, south, east, west, shape, api_key):
    """Elevation for the bbox at *shape* from the first source that answers, for
    the tiles the h5 store lacks. Returns ``(grid, label)``; raises RuntimeError
    with every source's reason when none does.

    Order: the local GEBCO folder (``config.json`` ``ocean_root``; no network),
    then OpenTopography SRTMGL3, or the coarser dataset its area cap routes a
    large box to (SRTM15Plus above 4.05M km2).
    """
    import time

    from geo2stl import (  # lazy: cycle geo2stl.dem_h5|geo2stl
        dem as _dem,  # fetch_local_dem lives there (dem imports this module)
    )
    from geo2stl.opentopo import dataset_for_area  # lazy: patched geo2stl.opentopo.dataset_for_area
    from geo2stl.tiles import get_tile_files  # lazy: patched geo2stl.tiles.get_tile_files

    reasons = []
    if get_tile_files():
        try:
            g = _dem.fetch_local_dem(north, south, east, west, max(shape), depth_scale=1.0,
                                water_scale=0.0, subtract_water=False)
            return (fit_grid(np.asarray(g, dtype=np.float32), shape),
                    DEM_SOURCE_INFO["local"]["label"])
        except Exception as exc:  # noqa: BLE001 - try the next source
            reasons.append(f"local tile store: {exc}")
    else:
        reasons.append("local tile store: no GeoTIFFs in config.json ocean_root")

    demtype = dataset_for_area("SRTMGL3", north, south, east, west)
    memo = (demtype, round(north, 5), round(south, 5), round(east, 5), round(west, 5))
    failed_at = _FALLBACK_FAILED.get(memo)
    if failed_at is not None and time.monotonic() - failed_at < _FALLBACK_RETRY_S:
        reasons.append(f"OpenTopography {demtype}: failed in the last "
                       f"{_FALLBACK_RETRY_S / 60:.0f} min, not retried")
    else:
        try:
            g = fetch_opentopo_dem(north, south, east, west, demtype=demtype,
                                   api_key=api_key, dim=max(shape))
            _FALLBACK_FAILED.pop(memo, None)
            return (fit_grid(np.asarray(g, dtype=np.float32), shape),
                    DEM_SOURCE_INFO[demtype]["label"])
        except Exception as exc:  # noqa: BLE001 - reported to the user below
            _FALLBACK_FAILED[memo] = time.monotonic()
            reasons.append(f"OpenTopography {demtype}: {exc}")
    raise RuntimeError("; ".join(reasons))


def _fetch_h5_with_fallback(north, south, east, west, dim, *, api_key=None, notes=None):
    """:func:`fetch_h5_dem`, with tiles missing from the store filled from
    :func:`_h5_fill_source`.

    A missing tile used to stay 0, so a box mostly outside the store came back as
    one flat plain with a few rectangles of relief (Amazon, 2026-10-14: 12 of 63
    tiles). When no fill source answers, the gap stays 0 and a note saying the
    coverage is incomplete goes to *notes* (the route shows it as
    ``source_note`` and does not cache the grid). SRTM has no bathymetry (sea is
    0), so fill values below 0 are raised to 0: a bathymetric fill (GEBCO,
    SRTM15Plus) would otherwise drop the sea kilometres at the tile seams.
    """
    cov: dict = {}
    # 2x the requested size, so the resize to dim still averages.
    grid = fetch_h5_dem(north, south, east, west,
                        max_px=2 * dim if dim else None, coverage=cov)
    missing = cov.get("missing_mask")
    if missing is None or not missing.any():
        return grid
    n_miss, n_need = len(cov["tiles_missing"]), len(cov["tiles_needed"])
    try:
        fill, label = _h5_fill_source(north, south, east, west, grid.shape, api_key)
    except RuntimeError as exc:
        msg = (f"Incomplete coverage: the local SRTM store lacks {n_miss} of {n_need} "
               f"tiles for this area, shown flat at sea level. No fallback source "
               f"answered ({exc}).")
        logger.warning(msg)
        if notes is not None:
            notes.append(msg)
        return grid
    fill = np.nan_to_num(np.maximum(fill.astype(np.float64), 0.0), nan=0.0)
    grid[missing] = fill[missing]
    logger.info("h5_local DEM: %d of %d tiles filled from %s", n_miss, n_need, label)
    return grid


# ---------------------------------------------------------------------------
# H5 tile constants (used by fetch_h5_dem and _geo_to_tile_pixel)
# ---------------------------------------------------------------------------

_H5_TILE_PX: int = 6000   # pixels per tile side
_H5_BAND_ROWS: int = 1024   # fetch_h5_dem reads each tile in row bands of about this size
#: SRTM's no-data value (voids: steep terrain, water); excluded from block means.
_SRTM_VOID: int = -32768
_H5_TILE_DEG: float = 5.0  # degrees per tile


def _geo_to_tile_pixel(lat: float, lon: float):
    """Return (tile_x, tile_y, pix_x, pix_y) for a geographic coordinate.

    Tile index convention: srtm_{tilX:02d}_{tilY:02d}
      tilX = floor(lon / 5) + 37  (1-indexed, 36 tiles wide)
      tilY = floor(-lat / 5) + 13 (1-indexed, northward from equator)
    """
    tx = int(math.floor(lon / _H5_TILE_DEG)) + 36 + 1
    ty = int(math.floor(-lat / _H5_TILE_DEG)) + 12 + 1
    px = (lon / _H5_TILE_DEG - math.floor(lon / _H5_TILE_DEG)) * _H5_TILE_PX
    py = (-lat / _H5_TILE_DEG - math.floor(-lat / _H5_TILE_DEG)) * _H5_TILE_PX
    return tx, ty, px, py


def fetch_h5_dem(
    north: float, south: float, east: float, west: float,
    h5_file: Path | None = None,
    max_px: int | None = None,
    coverage: dict | None = None,
) -> np.ndarray:
    """
    Read elevation from the local SRTM HDF5 tile store (strm_data.h5).

    The store holds only the tiles someone put in it (94 of the ~870 SRTM land
    tiles on the 2026-10-14 PC), so a large box can be mostly missing. Pass a
    dict as *coverage* to learn which: it receives ``tiles_needed`` (keys of the
    tiles the box overlaps), ``tiles_missing`` (those not in the store) and
    ``missing_mask`` (bool, output shape: cells inside a missing tile, which hold
    0). :func:`_fetch_h5_with_fallback` fills them from another source.

    The h5 file stores SRTM3 tiles at 6000Ã—6000 px per 5Â° tile (~90m/px).
    SRTM voids (-32768) are excluded; real below-sea-level ground stays negative.
    Returns a float64 array cropped to the requested bbox at native resolution, or
    with ``max_px`` the mean of each k x k block so the longer side is about
    ``max_px``. Tiles are read one at a time, in row bands, and summed into the
    output, so memory stays at one band: a 40 x 34 degree box is 40,800 x 48,000
    native pixels, which as a full mosaic plus float64 crop needed ~20 GB and
    killed the server. Block means, not every k-th pixel: at k = 40 a single
    90 m sample per 3.6 km aliases peaks and valleys. The caller resizes to the
    display resolution; finished DEMs are cached per request by the server.

    Tile naming convention: srtm_{tilX:02d}_{tilY:02d}
      tilX = floor(lon / 5) + 37     (1-indexed, 36 tiles wide)
      tilY = floor(-lat / 5) + 13    (1-indexed, northward from equator)
    Each tile is 6000Ã—6000 pixels covering 5Â° Ã— 5Â°.

    Future: if h5 file is absent, fall back to OpenTopography SRTMGL3 API
    (same 90m data, global) or Google Earth Engine SRTM/NASADEM (30m).
    """
    if h5_file is None:
        h5_file = _H5_SRTM_FILE
    if not h5_file or not Path(h5_file).exists():
        raise FileNotFoundError(f"SRTM h5 file not found: {h5_file}")

    try:
        import h5py
    except ImportError as exc:
        raise ImportError(
            "h5py is required for h5_local DEM source: pip install h5py") from exc

    tx1, ty1, px1, py1 = _geo_to_tile_pixel(north, west)
    tx2, ty2, px2, py2 = _geo_to_tile_pixel(south, east)

    # Pixel extents span possibly multiple tiles
    px2_abs = (tx2 - tx1) * _H5_TILE_PX + px2
    py2_abs = (ty2 - ty1) * _H5_TILE_PX + py2

    x1i, y1i = int(round(px1)), int(round(py1))
    x2i, y2i = int(round(px2_abs)), int(round(py2_abs))
    span_x = (tx2 - tx1 + 1)
    span_y = (ty2 - ty1 + 1)
    x1i, y1i = max(0, x1i), max(0, y1i)
    x2i = min(span_x * _H5_TILE_PX, x2i)
    y2i = min(span_y * _H5_TILE_PX, y2i)
    step = max(1, max(y2i - y1i, x2i - x1i) // max_px) if max_px else 1
    out_h = -(-(y2i - y1i) // step)
    out_w = -(-(x2i - x1i) // step)
    total = np.zeros((out_h, out_w), dtype=np.float64)
    count = np.zeros((out_h, out_w), dtype=np.float64)

    # The datasets are stored row=lat (north at row 0), col=lon; iy walks tile rows
    # southward, ix walks tile columns eastward. A transpose used to be applied
    # here, which swapped the pixel axes and silently sampled a point elsewhere in
    # the same 5-degree tile: Breckenridge read 1745-2029 m instead of its true
    # 2860-4210 m. Verified against SRTMGL1/COP30 for the same bbox.
    band = max(step, (_H5_BAND_ROWS // step) * step)
    tiles_found = 0
    tiles_needed: list[str] = []
    tiles_missing: list[str] = []
    missing_mask = np.zeros((out_h, out_w), dtype=bool)
    with h5py.File(str(h5_file), "r") as fh:
        for ix, iy in _product(range(span_x), range(span_y)):
            key = f"srtm_{tx1 + ix:02d}_{ty1 + iy:02d}"
            r0, c0 = iy * _H5_TILE_PX, ix * _H5_TILE_PX
            if key not in fh:
                # Global rows / cols this tile would cover inside the box; a box edge
                # on a tile boundary touches the next tile with zero width.
                ga, gb = max(y1i, r0), min(y2i, r0 + _H5_TILE_PX)
                ca, cb = max(x1i, c0), min(x2i, c0 + _H5_TILE_PX)
                if ga < gb and ca < cb:
                    tiles_needed.append(key)
                    tiles_missing.append(key)
                    missing_mask[(ga - y1i) // step:-(-(gb - y1i) // step),
                                 (ca - x1i) // step:-(-(cb - x1i) // step)] = True
                    logger.debug(f"h5 tile missing: {key}")
                continue
            tiles_found += 1
            ds = fh[key]
            # Global rows / cols of this tile inside the box.
            ga, gb = max(y1i, r0), min(y2i, r0 + min(ds.shape[0], _H5_TILE_PX))
            ca, cb = max(x1i, c0), min(x2i, c0 + min(ds.shape[1], _H5_TILE_PX))
            if ga >= gb or ca >= cb:
                continue
            tiles_needed.append(key)
            ocol = (np.arange(ca, cb) - x1i) // step
            cstarts = np.flatnonzero(np.r_[True, ocol[1:] != ocol[:-1]])
            for ra in range(ga, gb, band):
                rb = min(gb, ra + band)
                raw = ds[ra - r0:rb - r0, ca - c0:cb - c0]
                valid = raw != _SRTM_VOID
                data = np.where(valid, raw, 0).astype(np.float64)
                orow = (np.arange(ra, rb) - y1i) // step
                rstarts = np.flatnonzero(np.r_[True, orow[1:] != orow[:-1]])
                sums = np.add.reduceat(np.add.reduceat(data, rstarts, axis=0), cstarts, axis=1)
                ns = np.add.reduceat(np.add.reduceat(valid.astype(np.float64), rstarts, axis=0),
                                     cstarts, axis=1)
                rr, cc = orow[rstarts][:, None], ocol[cstarts][None, :]
                total[rr, cc] += sums
                count[rr, cc] += ns

    if tiles_found == 0:
        raise FileNotFoundError(
            f"h5 file '{Path(h5_file).name}' contains no tiles covering "
            f"bbox ({north},{south},{east},{west})"
        )
    # Voids (-32768) are left out of each block's mean; a cell with no valid sample (a
    # missing tile, an all-void block) stays 0, as the old mosaic did. Real negatives
    # (Dead Sea, polders) are kept: they used to be floored at 0 together with the
    # voids (PA-15); the caller scales sub-zero values by depth_scale as for the other
    # sources.
    cropped = np.divide(total, count, out=np.zeros_like(total), where=count > 0)
    # A block straddling a present and a missing tile has real samples: not missing.
    missing_mask &= count == 0
    if coverage is not None:
        coverage.update(tiles_needed=tiles_needed, tiles_missing=tiles_missing,
                        missing_mask=missing_mask)
    if tiles_missing:
        logger.warning("h5_local DEM: %d of %d tiles missing from %s: %s",
                       len(tiles_missing), len(tiles_needed), Path(h5_file).name,
                       ", ".join(tiles_missing))
    logger.info(
        f"h5_local DEM: bbox=({north},{south},{east},{west}) "
        f"shape={cropped.shape} step={step} h5={Path(h5_file).name}"
    )
    return cropped


def fetch_esa_water_layer(
    north: float, south: float, east: float, west: float, dim: int
) -> np.ndarray:
    """Open water (sea and lakes) at *dim* on the longer side: 0 = land, 1 = water.

    :func:`geo2stl.hydrology.water_surface_mask` - ESA WorldCover class 80 plus its
    no-data (the ocean: WorldCover maps land only) united with the sea of the
    local elevation store. Class 80 alone left the open sea out, so the
    composite lowered lakes and rivers but not the sea, and every river mouth
    became a notch in the coast.
    """
    from geo2stl.hydrology import water_surface_mask  # lazy: cycle geo2stl.dem_h5|geo2stl.hydrology

    lat_span, lon_span = abs(north - south), abs(east - west)
    if lat_span >= lon_span:
        out_h, out_w = dim, max(1, int(round(dim * lon_span / max(lat_span, 1e-12))))
    else:
        out_h, out_w = max(1, int(round(dim * lat_span / lon_span))), dim
    water = water_surface_mask(north, south, east, west, (out_h, out_w))
    if water is None:
        return np.zeros((out_h, out_w), dtype=np.float64)
    return water.astype(np.float64)
