"""ESA WorldCover land cover read from ESA's public AWS Cloud-Optimised GeoTIFFs.

No account and no sign-in: the 3x3-degree tiles sit in a public S3 bucket and only the
window a request needs is fetched by HTTP range read (``/vsicurl/``). Output matches
what :func:`geo2stl.sat2stl.fetch_bbox_image` returns for ``dataset="esa"`` from Earth
Engine: north-up uint8 class codes, shape from the bbox and scale. A missing tile (HTTP
404) is ocean and comes back as class 0 (no data). Network errors raise, so the caller
can fall back to Earth Engine.
"""
from __future__ import annotations

import functools
import logging
import math

import numpy as np

from geo2stl.geo import M_PER_DEG_LAT

logger = logging.getLogger(__name__)

BASE_URL = ("https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
            "ESA_WorldCover_10m_2021_v200_{name}_Map.tif")
TILE_DEG = 3
_TIMEOUT_S = 20


def tile_name(lat0: int, lon0: int) -> str:
    """Tile name from its SW corner, e.g. (36, -6) -> ``N36W006``."""
    return f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}"


def tiles_for_bbox(N, S, E, W) -> list[tuple[int, int]]:
    """SW corners ``(lat0, lon0)`` of every tile the bbox touches."""
    lat_lo = math.floor(S / TILE_DEG) * TILE_DEG
    lat_hi = math.floor(N / TILE_DEG) * TILE_DEG
    lon_lo = math.floor(W / TILE_DEG) * TILE_DEG
    lon_hi = math.floor(E / TILE_DEG) * TILE_DEG
    # a bbox edge exactly on a tile border does not touch the next tile
    if lat_hi > lat_lo and N == lat_hi:
        lat_hi -= TILE_DEG
    if lon_hi > lon_lo and E == lon_hi:
        lon_hi -= TILE_DEG
    return [(la, lo) for la in range(lat_lo, lat_hi + 1, TILE_DEG)
            for lo in range(lon_lo, lon_hi + 1, TILE_DEG)]


def grid_shape(N, S, E, W, scale) -> tuple[int, int]:
    """(rows, cols) of the grid Earth Engine returns: ``scale`` m converted to degrees."""
    h = max(1, round(abs(N - S) * M_PER_DEG_LAT / scale))
    w = max(1, round(abs(E - W) * M_PER_DEG_LAT / scale))
    return h, w


@functools.lru_cache(maxsize=512)
def _tile_exists(name: str) -> bool:
    """True if the tile is published, False on 404 (ocean); anything else raises."""
    import requests
    r = requests.head(BASE_URL.format(name=name), timeout=_TIMEOUT_S)
    if r.status_code == 404 or r.status_code == 403:   # S3 answers 403 for a missing key
        return False
    r.raise_for_status()
    return True


def _read_block(name, bounds, shape) -> np.ndarray:
    """Read ``bounds`` (W, S, E, N) of one tile resampled to ``shape`` (nearest)."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds

    env = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
               GDAL_HTTP_TIMEOUT=str(_TIMEOUT_S), GDAL_HTTP_MAX_RETRY="2")
    with rasterio.Env(**env), rasterio.open("/vsicurl/" + BASE_URL.format(name=name)) as ds:
        win = from_bounds(*bounds, transform=ds.transform)
        return ds.read(1, window=win, out_shape=shape, resampling=Resampling.nearest,
                       boundless=True, fill_value=0).astype(np.uint8)


def fetch_worldcover(N, S, E, W, scale) -> np.ndarray:
    """WorldCover class grid for the bbox at ``scale`` m/px, uint8, north-up."""
    h, w = grid_shape(N, S, E, W, scale)
    out = np.zeros((h, w), dtype=np.uint8)
    dx, dy = (E - W) / w, (N - S) / h
    for lat0, lon0 in tiles_for_bbox(N, S, E, W):
        # output pixels whose centre lies in this tile
        c0 = max(0, math.ceil((lon0 - W) / dx - 0.5))
        c1 = min(w, math.ceil((lon0 + TILE_DEG - W) / dx - 0.5))
        r0 = max(0, math.ceil((N - (lat0 + TILE_DEG)) / dy - 0.5))
        r1 = min(h, math.ceil((N - lat0) / dy - 0.5))
        if c1 <= c0 or r1 <= r0:
            continue
        name = tile_name(lat0, lon0)
        if not _tile_exists(name):
            continue                      # ocean: stays 0
        bounds = (W + c0 * dx, N - r1 * dy, W + c1 * dx, N - r0 * dy)
        out[r0:r1, c0:c1] = _read_block(name, bounds, (r1 - r0, c1 - c0))
    return out
