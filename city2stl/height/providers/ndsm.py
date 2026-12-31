"""
nDSM provider — Normalized Digital Surface Model from GLO-30 minus SRTM.

GLO-30 (Copernicus DEM) = DSM including buildings + vegetation (~30 m tiles).
SRTM (NASA/USGS Shuttle Radar Topography Mission) = bare-earth DTM (~30 m).
nDSM = GLO-30 − SRTM ≈ building/vegetation height above ground.

Data sources:
  - GLO-30: AWS Open Data COG tiles, read by HTTP range through
            geo2stl.copernicus_aws (no auth; withheld tiles fall back to GLO-90)
  - SRTM:   OpenTopography global DEM API (requires OPENTOPO_API_KEY)

FABDEM (Bristol uni) was the original DTM source until its tiles went 404
in early 2026; its fallback was removed 2026-10-05.

Coverage: SRTM's, 56°S to 60°N (GLO-30 is global).
Resolution: ~30 m.
"""

from __future__ import annotations

import logging

import numpy as np

from city2stl.height import BBox, HeightResult, _resample
from geo2stl import copernicus_aws, opentopo

from ._cache import (
    assert_declared,
    make_cache_key,
    read_height_result,
    write_height_result,
)

logger = logging.getLogger(__name__)

assert_declared("ndsm")  # 90 days

NDSM_CONFIDENCE = 0.8

# Both the DSM and the DTM behind this provider are 1-arcsecond global products,
# so the finest real detail an nDSM pixel can carry is about 30 m regardless of
# how densely the output grid is sampled. Reporting the output grid spacing here
# instead -- which this provider used to do -- claims a resolution the data does
# not have, and the merge reads this field to decide which source resolves a
# building. See `resolution_priority` in city2stl/height/__init__.py.
NDSM_RESOLUTION_M = 30.0

# OpenTopography global DEM API (geo2stl.opentopo) — used to fetch SRTM as DTM source.
_OT_TIMEOUT = 120


# GeoTIFF parsing (rasterio→PIL fallback) is shared across DEM providers.
from ._raster import read_geotiff_bytes as _parse_tiff_bytes  # noqa: E402


def _fetch_srtm_opentopo(bbox: BBox, api_key: str | None) -> np.ndarray | None:
    """Fetch SRTM 30m DTM for *bbox* from OpenTopography API.

    Returns float32 array or None on failure (including when no key is set:
    *api_key*, else ``geo2stl.opentopo.get_api_key()``).
    """
    api_key = api_key or opentopo.get_api_key()
    if not api_key:
        logger.warning("nDSM: OPENTOPO_API_KEY not set; cannot fetch SRTM DTM")
        return None
    north, south, east, west = bbox
    try:
        logger.info("nDSM: fetching SRTM via OpenTopography for "
                    "N=%.3f S=%.3f E=%.3f W=%.3f", north, south, east, west)
        data = opentopo.request_geotiff("SRTMGL1", north, south, east, west,
                                        api_key=api_key, timeout=_OT_TIMEOUT)
        return _parse_tiff_bytes(data)
    except Exception as e:  # noqa: BLE001 reason: optional provider; None makes the caller fall back, logged
        logger.warning("nDSM: SRTM OpenTopography fetch failed: %s", e)
        return None


# ── Public API ───────────────────────────────────────────────────

class NDSMProvider:
    """nDSM = GLO-30 DSM − SRTM DTM.  ~30 m, 56°S–60°N, needs an OpenTopography key."""

    name = "ndsm"

    def __init__(self, api_key: str | None = None) -> None:
        """*api_key* is the OpenTopography key for the SRTM DTM; when omitted,
        ``geo2stl.opentopo.get_api_key()`` ($OPENTOPO_API_KEY / config.json) is used."""
        self.api_key = api_key

    def covers(self, bbox: BBox) -> bool:
        """SRTM (the DTM) covers 56°S to 60°N."""
        north, south, _, _ = bbox
        return -56 <= south and north <= 60

    def fetch_heights(self, bbox: BBox, dim: tuple[int, int]) -> HeightResult:
        """Fetch nDSM for *bbox*, resample to *dim* = (H, W)."""

        north, south, east, west = bbox
        cache_key = make_cache_key("ndsm", north, south, east, west,
                                   {"dim": list(dim)})

        # Check merged cache
        hit = read_height_result("ndsm", cache_key, self.name, 30.0)
        if hit is not None:
            return hit

        # DTM first: SRTM via OpenTopography. Without it there is nothing to subtract, so
        # skip the DSM read. Not cached: a missing key / rate limit is transient, and an
        # all-NaN result would otherwise be served for 90 days.
        dtm = _fetch_srtm_opentopo(bbox, self.api_key)
        if dtm is None:
            logger.warning("nDSM: SRTM DTM not available; returning empty result (not cached)")
            return HeightResult.empty(dim, self.name, NDSM_RESOLUTION_M)

        # DSM: Copernicus DEM on the DTM's own grid, so the two align pixel for pixel.
        try:
            dsm = copernicus_aws.fetch_copernicus_grid(
                north, south, east, west, tuple(dtm.shape), "30m")
        except Exception as e:  # noqa: BLE001 - no DSM means no nDSM, as for a missing tile
            logger.warning("nDSM: Copernicus DSM fetch failed: %s", e)
            dsm = None
        if dsm is None or dsm.size == 0 or not np.any(dsm):
            logger.warning("nDSM: no DSM data for bbox")
            raster = np.full(dim, np.nan, dtype=np.float32)
            conf = np.zeros(dim, dtype=np.float32)
            return HeightResult(raster, conf, self.name, 30.0)

        # nDSM = DSM - DTM
        ndsm = dsm.astype(np.float32) - dtm.astype(np.float32)

        # Clamp negative values (below-ground artefacts) to 0
        ndsm = np.where(ndsm < 0, 0.0, ndsm).astype(np.float32)

        # Resample to target dim
        raster = _resample(ndsm, dim)
        confidence = np.where(np.isnan(raster), 0.0, NDSM_CONFIDENCE).astype(np.float32)

        result = HeightResult(raster, confidence, self.name, NDSM_RESOLUTION_M)

        if not np.isfinite(raster).any():
            logger.warning("nDSM: result is all-NaN; not caching")
            return result

        # Cache
        write_height_result("ndsm", cache_key, result)

        return result
