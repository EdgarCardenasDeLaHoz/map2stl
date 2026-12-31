"""IDEE MDT: Spain's lidar bare-earth ground model as a DEM source (free, no key).

The Spanish national geographic institute (IGN/CNIG) publishes the PNOA lidar ground model
through the INSPIRE elevation WCS at ``servicios.idee.es/wcs-inspire/mdt``. Coverages in
geographic coordinates (``Elevacion4258_<step m>``, ETRS89 = WGS84 to well under a metre):

- ``_5``: 5 m (0.000045 deg), whole metres (int16)
- ``_25``, ``_200``, ``_500``, ``_1000``: coarser versions of the same model

The server refuses any request over 4096 px a side (``MAXSIZE=4096``), so a box takes the
finest coverage that fits: 5 m up to ~20 km, 25 m up to ~100 km, then 200 m.

Two quirks:

- **Whole metres.** On a gentle slope the int16 values form 1 m terraces (0.36 mm on a
  true-scale print at 1 mm = 2.8 m). :func:`dequantise` smooths them away while keeping
  every cell within half a metre of the published value, so no real relief moves.
- **Zero outside Spain.** Cells outside the survey (Portugal, France, the sea) read 0,
  indistinguishable from sea level. :func:`covers` refuses a box whose centre is outside
  Spain's rough extent, and :func:`native_grid` one that reads 0 almost everywhere
  (Portugal, open sea); a box straddling the border gets 0 m beyond it.

Measured 2026-12-23 on the Alhambra hill (Granada): SRTM 30 m differs from this model by a
median 3.2 m (p90 9.5 m) and fills the hill's ravines by up to 20 m
(``docs/issues.md``, "SRTM terrain on the Alhambra hill").
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import numpy as np

from geo2stl import cache as _geo_cache
from geo2stl import net
from geo2stl.errors import InputError
from geo2stl.perf import perf_step
from geo2stl.raster import _fit_shape, read_geotiff

logger = logging.getLogger(__name__)

SOURCE_ID = "IDEE_MDT"
LABEL = "Spain lidar ground 5m (IDEE MDT)"
RESOLUTION_M = 5
#: 0.000045 deg, the 5 m coverage's step.
ARCSEC = 0.162
WCS_URL = "https://servicios.idee.es/wcs-inspire/mdt"
MAX_PX = 4096
#: (coverage, step in degrees), finest first.
COVERAGES = (("Elevacion4258_5", 0.000045), ("Elevacion4258_25", 0.000225),
             ("Elevacion4258_200", 0.0018), ("Elevacion4258_500", 0.0045),
             ("Elevacion4258_1000", 0.009))
#: Mainland Spain + Balearics, Canary Islands, Ceuta/Melilla in the first box (n, s, e, w).
EXTENTS = ((43.9, 35.2, 4.4, -9.4), (29.5, 27.6, -13.3, -18.2))
#: A box whose cells are almost all 0 m is outside the survey (or all sea): refused.
ALL_ZERO_SHARE = 0.99
#: Version of the smoothed grid on disk; bump when :func:`dequantise` changes.
DEQUANT_VERSION = 1
CACHE_PATH: Path = _geo_cache.CACHE_ROOT / "idee_mdt"
NOTE = "Spain only (mainland, Balearics, Canaries). Free lidar ground model, 5 m up to ~20 km boxes."


class OutsideCoverage(RuntimeError, InputError):
    """The box is not in Spain, where the model has data."""
    http_status = 400


def covers(north: float, south: float, east: float, west: float) -> bool:
    """Whether the box's centre lies in the survey's extent."""
    lat, lon = (north + south) / 2, (east + west) / 2
    return any(s <= lat <= n and w <= lon <= e for n, s, e, w in EXTENTS)


#: Other countries' land may fill at most this share of a box (slack for Natural Earth's
#: border lines) for the model to be the default there (Iberia: Portugal would print at
#: 0 m; Gibraltar: the Rock and Morocco).
FOREIGN_LAND_MAX = 0.002
#: Natural Earth codes of land the survey covers (Spain; Ceuta and Melilla are part of it).
COUNTRY_CODES = frozenset({"ESP"})


def covers_whole_box(north: float, south: float, east: float, west: float) -> bool:
    """Whether the model has ground for the whole box: Spain's extent, and no more than
    :data:`FOREIGN_LAND_MAX` of the box on other countries' land (sea is fine: it reads 0 m).

    False when the country polygons cannot be read, so the default never lands on a source
    that might print a neighbour flat.
    """
    if not covers(north, south, east, west):
        return False
    try:
        from geo2stl.borders import land_share_by_country  # lazy: optional geo2stl
        shares = land_share_by_country(north, south, east, west)
    except Exception as exc:  # noqa: BLE001 - no borders file: be conservative
        logger.warning("IDEE MDT coverage check skipped (%s); not the default here", exc)
        return False
    foreign = sum(v for k, v in shares.items() if k not in COUNTRY_CODES)
    return foreign <= FOREIGN_LAND_MAX and any(k in COUNTRY_CODES for k in shares)


def coverage_for(north: float, south: float, east: float, west: float) -> tuple[str, float]:
    """The finest coverage whose grid over the box fits the server's 4096 px cap."""
    span = max(abs(north - south), abs(east - west))
    for cov, step in COVERAGES:
        if span / step <= MAX_PX - 2:
            return cov, step
    return COVERAGES[-1]


def dequantise(q: np.ndarray, iterations: int = 24, sigma: float = 1.5) -> np.ndarray:
    """Smooth whole-metre heights while keeping each cell within +-0.5 m of its value.

    Repeated Gaussian smoothing, clipped after each pass to the interval the rounded value
    came from: terraces on gentle slopes become ramps; cliffs and ridges, whose neighbours
    differ by more than a metre, cannot move more than the rounding did.
    """
    from scipy.ndimage import gaussian_filter

    q = np.asarray(q, dtype=np.float32)
    lo, hi = q - 0.5, q + 0.5
    z = q.copy()
    for _ in range(iterations):
        z = np.clip(gaussian_filter(z, sigma, mode="nearest"), lo, hi)
    return z


def _request(cov: str, north: float, south: float, east: float, west: float) -> bytes:
    import requests

    params = [("SERVICE", "WCS"), ("VERSION", "2.0.1"), ("REQUEST", "GetCoverage"),
              ("COVERAGEID", cov), ("FORMAT", "image/tiff"),
              ("SUBSET", f"lat({south:.6f},{north:.6f})"),
              ("SUBSET", f"long({west:.6f},{east:.6f})")]
    try:
        resp = net.get(WCS_URL, params=params, timeout=180)
    except requests.RequestException as exc:
        raise RuntimeError(f"IDEE MDT: {WCS_URL} unreachable ({exc})") from exc
    if resp.status_code != 200 or resp.content[:2] not in (b"II", b"MM"):
        raise RuntimeError(f"IDEE MDT answered HTTP {resp.status_code}: "
                           f"{resp.text[:200].strip()!r}")
    return resp.content


def _key(cov: str, north: float, south: float, east: float, west: float) -> str:
    return hashlib.md5(f"{cov}_{north:.5f}_{south:.5f}_{east:.5f}_{west:.5f}".encode()).hexdigest()


def _raw(cov: str, north: float, south: float, east: float, west: float) -> np.ndarray:
    """The coverage's whole-metre grid over the box, downloaded once (cached GeoTIFF)."""
    CACHE_PATH.mkdir(parents=True, exist_ok=True)
    tif = CACHE_PATH / f"{_key(cov, north, south, east, west)}.tif"
    if not tif.exists():
        logger.info("Fetching IDEE MDT %s bbox=(%s,%s,%s,%s)", cov, north, south, east, west)
        with perf_step("idee_mdt_download", coverage=cov, bbox=[north, south, east, west]):
            blob = _request(cov, north, south, east, west)
        _geo_cache.atomic_write(tif, lambda f: f.write(blob))
    try:
        q = read_geotiff(tif, dtype=np.float32)[0]
    except Exception as exc:  # noqa: BLE001 - a corrupt cached file must not be trusted again
        tif.unlink(missing_ok=True)
        raise RuntimeError(f"Cannot read the IDEE MDT GeoTIFF: {exc}") from exc
    if q.size == 0:
        raise RuntimeError("IDEE MDT returned an empty raster for this box.")
    return q


#: Cells on the longer side for the relief estimate: enough to find hills, small to fetch.
RELIEF_PX = 100


def relief_m(north: float, south: float, east: float, west: float) -> float:
    """Land relief of the box (2nd to 98th percentile, metres) from the coarsest coverage that
    still has RELIEF_PX cells on the longer side; one small cached request."""
    span = max(abs(north - south), abs(east - west))
    usable = [(c, s) for c, s in COVERAGES if RELIEF_PX <= span / s <= MAX_PX - 2]
    cov = usable[-1][0] if usable else coverage_for(north, south, east, west)[0]
    q = _raw(cov, north, south, east, west)
    land = q[np.isfinite(q) & (q > 0.5)]
    if land.size < 4:
        raise OutsideCoverage("IDEE MDT has no ground in this box.")
    return float(np.percentile(land, 98) - np.percentile(land, 2))


def native_grid(north: float, south: float, east: float, west: float) -> np.ndarray:
    """The smoothed ground model over the box at its coverage's own step (float32, metres).

    Cached on disk per (coverage, box): the GeoTIFF as downloaded, and the smoothed grid.
    """
    if not covers(north, south, east, west):
        raise OutsideCoverage(
            "The Spain lidar ground model (IDEE MDT) covers Spain only; choose another "
            "DEM source for this region.")
    cov, _step = coverage_for(north, south, east, west)
    key = _key(cov, north, south, east, west)
    npy = CACHE_PATH / f"{key}.v{DEQUANT_VERSION}.npy"
    if npy.exists():
        try:
            return np.load(npy)
        except (OSError, ValueError):
            npy.unlink(missing_ok=True)
    q = _raw(cov, north, south, east, west)
    if np.mean(np.nan_to_num(q, nan=0.0) == 0) > ALL_ZERO_SHARE:
        # Portugal lies inside the rough extent; the survey reads 0 there, as on the sea.
        raise OutsideCoverage(
            "The Spain lidar ground model (IDEE MDT) has no ground here (outside Spain, or "
            "all sea); choose another DEM source for this region.")
    grid = dequantise(np.nan_to_num(q, nan=0.0))
    _geo_cache.atomic_write(npy, lambda f: np.save(f, grid))
    return grid


def fetch_idee_mdt(north: float, south: float, east: float, west: float, dim: int) -> np.ndarray:
    """Ground elevation (metres, float64) over the box, longer side *dim* px, bilinear."""
    from scipy.ndimage import zoom


    grid = native_grid(north, south, east, west)
    rows, cols = _fit_shape(grid.shape[0], grid.shape[1], dim)
    if (rows, cols) == grid.shape:
        return grid.astype(np.float64)
    out = zoom(grid, (rows / grid.shape[0], cols / grid.shape[1]), order=1, mode="nearest",
               grid_mode=True)
    return out[:rows, :cols].astype(np.float64)
