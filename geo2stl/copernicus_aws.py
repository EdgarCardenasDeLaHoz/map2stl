"""Copernicus DEM (GLO-30 / GLO-90) read from AWS Open Data: a global DEM with no key.

OpenTopography needs an API key and allows 50 calls a day. The same Copernicus surface
model is published free as Cloud-Optimised GeoTIFFs in two public S3 buckets, one tile per
1x1 degree cell named by its south-west corner; only the window a request needs is fetched
by HTTP range read (``/vsicurl/``), from the COG's overviews when the box is large.

- ``copernicus-dem-30m`` (GLO-30, ~30 m) for a box whose output cells are under
  :data:`COARSE_CELL_M`, and no larger than OpenTopography's COP30 cap.
- ``copernicus-dem-90m`` (GLO-90, ~90 m) otherwise, up to MAX_TILES one-degree tiles.

A tile that is not published (HTTP 404: verified live for both an ocean tile and one
withheld from GLO-30) is open sea and reads 0 m. Any other status (403, 5xx) and network
errors raise, so nothing wrong is cached. Output matches
:func:`geo2stl.opentopo.fetch_opentopo_dem`: float64 metres, longer side *dim*.
"""
from __future__ import annotations

import functools
import hashlib
import io
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from geo2stl import cache as _geo_cache
from geo2stl import net
from geo2stl.errors import TooLargeError, UpstreamError
from geo2stl.geo import M_PER_DEG_LAT
from geo2stl.opentopo import OPENTOPO_DATASETS, bbox_area_km2
from geo2stl.raster import _fit_shape

logger = logging.getLogger(__name__)

SOURCE_ID = "COP_AWS"
LABEL = "Copernicus DEM 30/90 m (free, no key)"
RESOLUTION_M = 30
NOTE = "Global, no API key (AWS Open Data). 30 m for small boxes, 90 m for large ones."

#: bucket id -> URL template; ``{name}`` is the tile folder/file stem.
BUCKETS = {
    "30m": ("https://copernicus-dem-30m.s3.amazonaws.com/"
            "Copernicus_DSM_COG_10_{tile}_DEM/Copernicus_DSM_COG_10_{tile}_DEM.tif"),
    "90m": ("https://copernicus-dem-90m.s3.amazonaws.com/"
            "Copernicus_DSM_COG_30_{tile}_DEM/Copernicus_DSM_COG_30_{tile}_DEM.tif"),
}
TILE_DEG = 1
#: Output cells this big or bigger (metres) are served from the 90 m bucket.
COARSE_CELL_M = 90.0
_TIMEOUT_S = 20
MAX_WORKERS = 16
#: A tile read that fails (truncated body, dropped connection) is retried on a fresh dataset handle
#: this many times, after these pauses (seconds), before the fetch fails.
TILE_RETRIES = 2
RETRY_BACKOFF_S = (1.0, 3.0)
_sleep = time.sleep   # seam: tests do not wait
MAX_TILES = 1500   # ~ 40 x 40 degrees; above this the caller falls back (geo2stl.dem._fetch_copernicus_aws)
#: Version of the grid on disk; bump when the resampling or stitching changes.
CACHE_VERSION = 2   # 2: tiles withheld from GLO-30 read from GLO-90 (v1 cached them flat)


class TileReadError(RuntimeError, UpstreamError):
    """A tile could not be read after its retries (names the tile); never a silent zero tile."""
    http_status = 502


class TooManyTiles(ValueError, TooLargeError):
    """The box needs more than MAX_TILES one-degree tiles (the caller uses a coarser model)."""
    http_status = 413

    def __init__(self, n_tiles: int, max_tiles: int | None = None):
        self.n_tiles = n_tiles
        self.max_tiles = MAX_TILES if max_tiles is None else max_tiles
        super().__init__(
            f"Copernicus DEM: this box needs {n_tiles:,} one-degree tiles; "
            f"at most {self.max_tiles:,} are read")


def cache_dir() -> Path:
    """Folder of cached grids (read at call time so tests can redirect the cache root)."""
    return _geo_cache.CACHE_ROOT / "copernicus_aws"


def tile_name(lat0: int, lon0: int) -> str:
    """Tile stem from its SW corner, e.g. (10, -76) -> ``N10_00_W076_00``."""
    return (f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}_00_"
            f"{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}_00")


def tile_url(lat0: int, lon0: int, bucket: str) -> str:
    return BUCKETS[bucket].format(tile=tile_name(lat0, lon0))


def tiles_for_bbox(N, S, E, W) -> list[tuple[int, int]]:
    """SW corners ``(lat0, lon0)`` of every 1-degree tile the bbox touches."""
    lat_lo, lat_hi = math.floor(S), math.floor(N)
    lon_lo, lon_hi = math.floor(W), math.floor(E)
    # a bbox edge exactly on a tile border does not touch the next tile
    if lat_hi > lat_lo and N == lat_hi:
        lat_hi -= 1
    if lon_hi > lon_lo and E == lon_hi:
        lon_hi -= 1
    return [(la, lo) for la in range(lat_lo, lat_hi + 1) for lo in range(lon_lo, lon_hi + 1)]


def grid_shape(N, S, E, W, dim) -> tuple[int, int]:
    """(rows, cols): longer side *dim*, aspect of the box in degrees (as a GeoTIFF's)."""
    h, w = abs(N - S), abs(E - W)
    return _fit_shape(max(1, round(h * 1e6)), max(1, round(w * 1e6)), int(dim))


def bucket_for(N, S, E, W, shape) -> str:
    """``"30m"`` or ``"90m"``; raises :class:`TooManyTiles` above MAX_TILES tiles.

    There is no area cap of the provider's own (OpenTopography's 4,050,000 km2 is its API's
    limit, not the data's): a 20 x 20 degree box (Colombia, 400 tiles) reads in ~90 s cold,
    from the overviews. MAX_TILES only stops a continent-sized box from opening thousands
    of connections.
    """
    area = bbox_area_km2(N, S, E, W)
    n_tiles = len(tiles_for_bbox(N, S, E, W))
    if n_tiles > MAX_TILES:
        raise TooManyTiles(n_tiles)
    rows, cols = shape
    lat_m = abs(N - S) * M_PER_DEG_LAT / rows
    lon_m = abs(E - W) * M_PER_DEG_LAT * math.cos(math.radians((N + S) / 2)) / cols
    if area > OPENTOPO_DATASETS["COP30"]["max_area_km2"] or max(lat_m, lon_m) >= COARSE_CELL_M:
        return "90m"
    return "30m"


@functools.lru_cache(maxsize=2048)
def _tile_exists(lat0: int, lon0: int, bucket: str) -> bool:
    """True if the tile is published, False on 404 (open sea); anything else raises.

    S3 answers 404 for a missing key in these public buckets. A 403 is a real fault (blocked
    or throttled), not sea. An exception is never cached by ``lru_cache``, so a failed probe
    is retried on the next call.
    """
    r = net.head(tile_url(lat0, lon0, bucket), timeout=_TIMEOUT_S)
    if r.status_code == 404:
        return False
    r.raise_for_status()
    return True


def _read_block(lat0, lon0, bucket, bounds, shape) -> np.ndarray:
    """Read ``bounds`` (W, S, E, N) of one tile resampled to ``shape`` (float32 metres)."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds

    env = net.gdal_http_env(_TIMEOUT_S, GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                            CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif", GDAL_HTTP_MULTIPLEX="YES",
                            GDAL_HTTP_VERSION="2", VSI_CACHE="TRUE")
    url = tile_url(lat0, lon0, bucket)
    net.check(url)
    with rasterio.Env(**env), rasterio.open("/vsicurl/" + url) as ds:
        win = from_bounds(*bounds, transform=ds.transform)
        # averaging when shrinking (GDAL then reads an overview), bilinear when enlarging
        shrink = max(win.height / shape[0], win.width / shape[1])
        method = Resampling.average if shrink > 1.5 else Resampling.bilinear
        return ds.read(1, window=win, out_shape=shape, resampling=method,
                       boundless=True, fill_value=0).astype(np.float32)


def _read_block_retrying(lat0, lon0, bucket, bounds, shape) -> np.ndarray:
    """:func:`_read_block` with up to ``TILE_RETRIES`` more tries on a read error.

    S3 under 16 parallel readers sometimes truncates a body ("TIFFFillTile: got 82846 bytes,
    expected 160488") or drops a connection; one such tile used to fail a 3-minute request that
    then succeeded on a second go. Each try opens a new dataset. Refusals by the network guard
    are not read errors and propagate at once.
    """
    from rasterio.errors import RasterioError  # lazy: optional rasterio

    for attempt in range(TILE_RETRIES + 1):
        try:
            return _read_block(lat0, lon0, bucket, bounds, shape)
        except (OSError, RasterioError) as exc:
            name = tile_name(lat0, lon0)
            if attempt >= TILE_RETRIES:
                raise TileReadError(
                    f"Copernicus tile {name} ({bucket}) failed after {attempt + 1} tries: {exc}") from exc
            logger.warning("Copernicus tile %s read failed (%s); retry %d/%d",
                           name, exc, attempt + 1, TILE_RETRIES)
            _sleep(RETRY_BACKOFF_S[min(attempt, len(RETRY_BACKOFF_S) - 1)])
    raise AssertionError("unreachable")  # pragma: no cover


def _read_tile(lat0, lon0, bucket, bounds, shape):
    """One tile's block, or None when the tile is not published (open sea).

    GLO-30 withholds some land tiles that GLO-90 publishes (Armenia and Azerbaijan, e.g.
    ``N40_00_E044_00``), so a tile missing from the 30 m bucket is read from the 90 m one
    before it is taken for open sea.
    """
    if _tile_exists(lat0, lon0, bucket):
        return _read_block_retrying(lat0, lon0, bucket, bounds, shape)
    if bucket == "30m" and _tile_exists(lat0, lon0, "90m"):
        return _read_block_retrying(lat0, lon0, "90m", bounds, shape)
    return None


def _stitch(N, S, E, W, shape, bucket, workers=MAX_WORKERS) -> np.ndarray:
    h, w = shape
    out = np.zeros((h, w), dtype=np.float32)
    dx, dy = (E - W) / w, (N - S) / h
    jobs = []
    for lat0, lon0 in tiles_for_bbox(N, S, E, W):
        # output pixels whose centre lies in this tile
        c0 = max(0, math.ceil((lon0 - W) / dx - 0.5))
        c1 = min(w, math.ceil((lon0 + TILE_DEG - W) / dx - 0.5))
        r0 = max(0, math.ceil((N - (lat0 + TILE_DEG)) / dy - 0.5))
        r1 = min(h, math.ceil((N - lat0) / dy - 0.5))
        if c1 <= c0 or r1 <= r0:
            continue
        bounds = (W + c0 * dx, N - r1 * dy, W + c1 * dx, N - r0 * dy)
        jobs.append((r0, r1, c0, c1, lat0, lon0, bounds))

    def run(job):
        r0, r1, c0, c1, lat0, lon0, bounds = job
        return _read_tile(lat0, lon0, bucket, bounds, (r1 - r0, c1 - c0))

    workers = max(1, min(workers, len(jobs)))
    if workers == 1:
        blocks = map(run, jobs)
    else:
        pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="copdem")
        blocks = pool.map(run, jobs)
    try:
        for (r0, r1, c0, c1, *_), block in zip(jobs, blocks, strict=True):
            if block is not None:             # None: open sea, stays 0
                out[r0:r1, c0:c1] = block
    finally:
        if workers > 1:
            pool.shutdown(wait=True, cancel_futures=True)
    return out


def fetch_copernicus_aws(north: float, south: float, east: float, west: float,
                         dim: int) -> np.ndarray:
    """Copernicus DEM elevation (metres, float64) over the box, longer side *dim* px.

    Cached on disk by (version, bucket, rounded bbox, shape). Raises TooManyTiles (a ValueError) for a
    box over MAX_TILES tiles (the caller then uses a coarser global model) and lets
    network errors propagate.
    """
    shape = grid_shape(north, south, east, west, dim)
    bucket = bucket_for(north, south, east, west, shape)
    return fetch_copernicus_grid(north, south, east, west, shape, bucket)


def fetch_copernicus_grid(north: float, south: float, east: float, west: float,
                          shape: tuple[int, int], bucket: str = "30m") -> np.ndarray:
    """Copernicus DEM (metres, float64) over the box on a given ``(rows, cols)`` grid.

    The cached body of :func:`fetch_copernicus_aws` with the shape and bucket chosen by the
    caller (a consumer that must align with another grid, e.g. nDSM with its DTM). Same
    cache key as :func:`fetch_copernicus_aws` for the same shape and bucket. Raises
    TooManyTiles above MAX_TILES tiles; network errors propagate.
    """
    shape = (int(shape[0]), int(shape[1]))
    if bucket not in BUCKETS:
        raise ValueError(f"unknown Copernicus bucket {bucket!r}; use one of {sorted(BUCKETS)}")
    n_tiles = len(tiles_for_bbox(north, south, east, west))
    if n_tiles > MAX_TILES:
        raise TooManyTiles(n_tiles)
    key = hashlib.md5(
        f"v{CACHE_VERSION}_{bucket}_{north:.5f}_{south:.5f}_{east:.5f}_{west:.5f}_"
        f"{shape[0]}x{shape[1]}".encode()).hexdigest()
    path = cache_dir() / f"{key}.npy"
    if path.exists():
        try:
            return np.load(path).astype(np.float64)
        except Exception as exc:  # noqa: BLE001 - a corrupt entry is refetched
            logger.warning("Bad Copernicus cache entry %s (%s); refetching", path.name, exc)
            path.unlink(missing_ok=True)
    logger.info("Fetching Copernicus DEM %s bbox=(%s,%s,%s,%s) shape=%s",
                bucket, north, south, east, west, shape)
    grid = _stitch(north, south, east, west, shape, bucket)
    if not grid.any():
        # Every tile answered 404 (open sea) or the box is flat at 0 m: not stored, so a tile
        # published later is picked up. The 404 probes are memoised, so a repeat is cheap.
        return grid.astype(np.float64)
    path.parent.mkdir(parents=True, exist_ok=True)

    def _save(f):
        buf = io.BytesIO()
        np.save(buf, grid)
        f.write(buf.getvalue())
    _geo_cache.atomic_write(path, _save)
    return grid.astype(np.float64)
