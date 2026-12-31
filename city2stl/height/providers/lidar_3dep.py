"""
US building heights via OpenTopography — Copernicus COP30 DSM minus SRTM DTM.

Replaces the old USGS 3DEP ImageServer approach, which served only a bare-earth
DTM so DSM − DTM was identically zero everywhere.

Strategy:
  DSM: Copernicus GLO-30 (COP30, 30 m) via OpenTopography global API
  DTM: NASA SRTM 30 m (SRTMGL1) via OpenTopography global API
  nDSM = COP30 − SRTM ≈ building/vegetation height above ground

Both products use the EGM2008 geoid so vertical datums are consistent.
COP30 was produced from TanDEM-X acquisitions (2011–2015) and captures
building tops; SRTM (2000) underestimates tall buildings, making the
difference a valid lower-bound nDSM.

Coverage: US (contiguous, Alaska, Hawaii, Puerto Rico and the USVI, Guam and the
Northern Marianas: ``US_EXTENTS``); falls back to the global NDSMProvider
for non-US regions via the provider registry coverage check.
Resolution: ~30 m.
Confidence: 0.82 (US-specific, slight advantage over global SRTM-only nDSM).
Requires: an OpenTopography API key, passed as ``LiDAR3DEPProvider(api_key=...)``
or ``geo2stl.opentopo.get_api_key()`` ($OPENTOPO_API_KEY / config.json).
"""

from __future__ import annotations

import logging

import numpy as np

from city2stl.height import BBox, HeightResult, _resample
from geo2stl import opentopo
from geo2stl.geo import NSEW

from ._cache import (
    assert_declared,
    make_cache_key,
    read_height_result,
    write_height_result,
)
from ._survey import intersects

logger = logging.getLogger(__name__)

assert_declared("lidar_3dep")

_CONFIDENCE = 0.82
_RESOLUTION_M = 30.0
_NAMESPACE = "lidar_3dep"
_TIMEOUT = 180


#: ``(north, south, east, west)`` boxes of the US and the territories USGS 3DEP has flown.
#: A bbox meeting any of them counts as US; the EPT project lookup is the real test.
#: Checked against every project in the USGS EPT boundary index (2026-10-09): Puerto Rico
#: and the USVI (``USGS_LPC_PR_PRVI_*_2018``, ``USGS_LPC_PR_PuertoRico_*``), Guam
#: (``Guam_2012``), the Northern Marianas (``PI_CNMI_*_2019``) and St. Lawrence Island
#: (``AK_NativeAKVillages_7_D22``, west of -170) sat outside the old three boxes, so the
#: EPT reader returned nothing for San Juan.
US_EXTENTS: dict[str, NSEW] = {
    "conus": (50.0, 24.0, -66.0, -125.0),
    "alaska": (72.0, 51.0, -129.9, -180.0),
    "aleutians_east_of_180": (53.5, 51.0, 180.0, 172.0),
    "hawaii": (23.0, 18.0, -154.0, -160.6),
    "puerto_rico_usvi": (18.6, 17.6, -64.5, -68.0),
    "guam_cnmi": (20.6, 13.2, 146.1, 144.6),
}


def _is_in_us(bbox: BBox | dict) -> bool:
    """True when ``bbox`` (an ``(n, s, e, w)`` tuple or a ``{north, ...}`` dict) overlaps the US."""
    return intersects(bbox, list(US_EXTENTS.values()))


def _get_api_key() -> str | None:
    return opentopo.get_api_key()


# GeoTIFF parsing (rasterio→PIL fallback) is shared across DEM providers.
from ._raster import read_geotiff_bytes as _parse_tiff_bytes  # noqa: E402


def _fetch_opentopo_dem(demtype: str, bbox: BBox, api_key: str,
                        label: str) -> np.ndarray | None:
    """Fetch a global DEM from OpenTopography (both products use same API)."""
    north, south, east, west = bbox
    logger.info("lidar_3dep: fetching %s for "
                "N=%.4f S=%.4f E=%.4f W=%.4f", label, north, south, east, west)
    try:
        data = opentopo.request_geotiff(demtype, north, south, east, west,
                                        api_key=api_key, timeout=_TIMEOUT)
    except Exception as e:  # noqa: BLE001 reason: optional provider; None makes the service try the next one, logged
        logger.warning("lidar_3dep: %s request failed: %s", label, e)
        return None
    return _parse_tiff_bytes(data)


class LiDAR3DEPProvider:
    """US building heights: COP30 DSM − 3DEP10m DTM via OpenTopography (~30 m)."""

    name = "lidar_3dep"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key

    def covers(self, bbox: BBox) -> bool:
        return _is_in_us(bbox)

    def fetch_heights(self, bbox: BBox, dim: tuple[int, int]) -> HeightResult:
        north, south, east, west = bbox
        cache_key = make_cache_key(_NAMESPACE, north, south, east, west,
                                   {"dim": list(dim)})

        hit = read_height_result(_NAMESPACE, cache_key, self.name, _RESOLUTION_M)
        if hit is not None:
            return hit

        api_key = self.api_key or _get_api_key()
        if not api_key:
            logger.warning("lidar_3dep: OPENTOPO_API_KEY not set; returning empty")
            return _empty_result(dim)

        dsm = _fetch_opentopo_dem("COP30", bbox, api_key, "COP30 DSM")
        if dsm is None:
            logger.warning("lidar_3dep: COP30 DSM unavailable")
            return _empty_result(dim)

        # SRTM (EGM2008) as DTM — same vertical datum as COP30, avoids datum mismatch
        dtm = _fetch_opentopo_dem("SRTMGL1", bbox, api_key, "SRTM DTM")
        if dtm is None:
            logger.warning("lidar_3dep: SRTM DTM unavailable; cannot compute nDSM")
            return _empty_result(dim)

        if dtm.shape != dsm.shape:
            dtm = _resample(dtm, dsm.shape)

        ndsm = np.where(dsm - dtm < 0, 0.0, dsm - dtm).astype(np.float32)

        if ndsm.shape != dim:
            ndsm = _resample(ndsm, dim)

        confidence = np.where(np.isnan(ndsm), 0.0, _CONFIDENCE).astype(np.float32)

        # The reported resolution is the source products' (COP30 minus SRTM),
        # not the output grid spacing. Sampling a 30 m difference onto a 512-cell
        # grid does not make it finer, and the merge ranks on this field.
        result = HeightResult(ndsm, confidence, self.name, _RESOLUTION_M)
        write_height_result(_NAMESPACE, cache_key, result)
        return result


def _empty_result(dim: tuple[int, int]) -> HeightResult:
    return HeightResult.empty(dim, "lidar_3dep", _RESOLUTION_M)
