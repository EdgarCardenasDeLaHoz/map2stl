"""USGS 3DEP: the United States' bare-earth ground model as a DEM source (free, no key).

The USGS 3D Elevation Program publishes its best available bare-earth model, 1 m lidar where
flown (most of the country) and 1/3 arc-second (~10 m) everywhere else in the lower 48,
Hawaii and Puerto Rico, as one dynamic mosaic through an ArcGIS ImageServer:
``elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage``.
Heights are float metres above NAVD88. Public domain.

Three quirks (probed 2026-12-23):

- **The server fits the box to the image.** It widens the requested box to the aspect of
  ``size``; :func:`_request` asks for the box's own aspect and :func:`fetch_usgs_3dep` warps
  the answer onto the exact box all the same.
- **Neighbours are filled.** Canada and Mexico come back with coarser heights, the sea with 0:
  only a box wholly on US land (:func:`covers_whole_box`) makes it the default.
- **One mosaic, mixed resolution.** It resamples to whatever cell is asked for; the module asks
  for half the region's pixel (never under 1 m, never over the 8000 px cap) and averages down.

Requests take 2-8 s (LZ77 compression cuts the download ~4x); cached per box and cell.
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
from pathlib import Path

import numpy as np

from geo2stl import cache as _geo_cache

logger = logging.getLogger(__name__)

SOURCE_ID = "USGS_3DEP"
LABEL = "USA lidar ground 1-10m (USGS 3DEP)"
PROVIDER = "USGS"
#: The resolution guaranteed everywhere (1/3 arc-second); 1 m lidar covers most of the country.
RESOLUTION_M = 10
ARCSEC = 1.0 / 3.0
FINEST_M = 1.0
URL = ("https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/"
       "exportImage")
MAX_PX = 8000
#: Lower 48, Alaska (IfSAR 5 m), Hawaii, Puerto Rico and the US Virgin Islands (n, s, e, w).
EXTENTS = ((49.5, 24.3, -66.8, -125.0), (71.5, 51.0, -129.9, -180.0),
           (22.4, 18.8, -154.7, -160.3), (18.6, 17.6, -64.5, -67.4))
COUNTRY_CODES = frozenset({"USA", "PRI", "VIR"})
CACHE_PATH: Path = _geo_cache.CACHE_ROOT / "usgs_3dep"
NOTE = ("USA only. Free bare-earth ground model: 1 m lidar where flown, 10 m elsewhere "
        "(USGS 3DEP).")
#: Cells on the longer side for the relief estimate.
RELIEF_PX = 128


class OutsideCoverage(RuntimeError):
    """The box is not in the United States."""


def covers(north: float, south: float, east: float, west: float) -> bool:
    """Whether the box's centre lies in the program's extent."""
    lat, lon = (north + south) / 2, (east + west) / 2
    return any(s <= lat <= n and w <= lon <= e for n, s, e, w in EXTENTS)


def covers_whole_box(north: float, south: float, east: float, west: float) -> bool:
    """Whether the whole box is on US land or sea (another country's land gets fill heights)."""
    if not covers(north, south, east, west):
        return False
    from geo2stl.borders import box_within_countries
    return box_within_countries(north, south, east, west, COUNTRY_CODES, SOURCE_ID)


def _box_m(north: float, south: float, east: float, west: float) -> tuple[float, float]:
    lat = math.radians((north + south) / 2)
    return abs(east - west) * 111_320 * math.cos(lat), abs(north - south) * 110_574


def _size(north: float, south: float, east: float, west: float, cell_m: float) -> tuple[int, int]:
    """(cols, rows) for *cell_m* cells, the box's own aspect in degrees, under the cap."""
    w_m, h_m = _box_m(north, south, east, west)
    cell = max(cell_m, FINEST_M)
    aspect = abs(east - west) / max(abs(north - south), 1e-12)   # degrees, as the server reads it
    # Enough columns for the cell across, and enough rows for it down; the image keeps the
    # box's aspect in degrees, so the finer axis sets both.
    cols = max(w_m / cell, h_m / cell * aspect)
    rows = cols / aspect
    scale = min(1.0, MAX_PX / max(cols, rows, 1.0))
    return max(2, int(round(cols * scale))), max(2, int(round(rows * scale)))


def _request(north: float, south: float, east: float, west: float, cols: int, rows: int) -> bytes:
    import requests

    params = {"bbox": f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}", "bboxSR": 4326,
              "imageSR": 4326, "size": f"{cols},{rows}", "format": "tiff", "pixelType": "F32",
              "interpolation": "RSP_BilinearInterpolation", "compression": "LZ77", "f": "image"}
    try:
        resp = requests.get(URL, params=params, timeout=300)
    except requests.RequestException as exc:
        raise RuntimeError(f"USGS 3DEP: {URL} unreachable ({exc})") from exc
    if resp.status_code != 200 or resp.content[:2] not in (b"II", b"MM"):
        raise RuntimeError(f"USGS 3DEP answered HTTP {resp.status_code}: "
                           f"{resp.text[:200].strip()!r}")
    return resp.content


def _raw(north: float, south: float, east: float, west: float, cols: int, rows: int):
    """(heights, transform) as served, from the cache when downloaded before."""
    import rasterio

    if not covers(north, south, east, west):
        raise OutsideCoverage("USGS 3DEP covers the United States only; choose another DEM "
                              "source for this region.")
    CACHE_PATH.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(f"{north:.6f}_{south:.6f}_{east:.6f}_{west:.6f}_{cols}x{rows}".encode()).hexdigest()
    tif = CACHE_PATH / f"{key}.tif"
    if not tif.exists():
        from geo2stl.perf import perf_step
        logger.info("Fetching USGS 3DEP %dx%d bbox=(%s,%s,%s,%s)", cols, rows, north, south, east, west)
        with perf_step("usgs_3dep_download", size=[cols, rows], bbox=[north, south, east, west]):
            blob = _request(north, south, east, west, cols, rows)
        _geo_cache.atomic_write(tif, lambda f: f.write(blob))
    try:
        with rasterio.open(io.BytesIO(tif.read_bytes())) as ds:
            z = ds.read(1).astype(np.float32)
            transform = ds.transform
    except Exception as exc:  # noqa: BLE001 - a corrupt cached file must not be trusted again
        tif.unlink(missing_ok=True)
        raise RuntimeError(f"Cannot read the USGS 3DEP GeoTIFF: {exc}") from exc
    z[~np.isfinite(z) | (np.abs(z) > 1e30)] = 0.0
    return z, transform


def fetch_usgs_3dep(north: float, south: float, east: float, west: float, dim: int) -> np.ndarray:
    """Ground elevation (metres, float64) over the box, longer side *dim* px.

    Asks for cells half the region's pixel (1 m at the finest) and averages them onto the
    exact box, so the server's box widening and resampling leave no trace.
    """
    from rasterio.transform import from_bounds
    from rasterio.warp import Resampling, reproject

    from geo2stl.raster import _fit_shape

    w_m, h_m = _box_m(north, south, east, west)
    rows, cols = _fit_shape(*_grid_rc(north, south, east, west), dim)
    cell = max(FINEST_M, max(w_m, h_m) / max(rows, cols) / 2)
    req_cols, req_rows = _size(north, south, east, west, cell)
    z, transform = _raw(north, south, east, west, req_cols, req_rows)
    out = np.zeros((rows, cols), np.float32)
    reproject(z, out, src_transform=transform, src_crs="EPSG:4326",
              dst_transform=from_bounds(west, south, east, north, cols, rows), dst_crs="EPSG:4326",
              resampling=Resampling.average)
    return out.astype(np.float64)


def _grid_rc(north: float, south: float, east: float, west: float) -> tuple[int, int]:
    """Rows and columns of a 1/3 arc-second grid over the box (the shape _fit_shape scales)."""
    step = ARCSEC / 3600.0
    return (max(1, int(round(abs(north - south) / step))),
            max(1, int(round(abs(east - west) / step))))


def sampling_step_deg(north: float, south: float, east: float, west: float) -> float:
    """Step of the real samples counted in the resolution hint: the guaranteed 10 m."""
    return ARCSEC / 3600.0


def relief_m(north: float, south: float, east: float, west: float) -> float:
    """Land relief of the box (2nd to 98th percentile, metres) on a 128-cell grid (one small
    request)."""
    z = fetch_usgs_3dep(north, south, east, west, RELIEF_PX)
    land = z[z > 0.5]
    if land.size < 4:
        raise OutsideCoverage("USGS 3DEP has no land in this box.")
    return float(np.percentile(land, 98) - np.percentile(land, 2))


fetch = fetch_usgs_3dep
