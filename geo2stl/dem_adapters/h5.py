"""The ``h5_local`` source: the local HDF5 SRTM3 store, falling back to SRTMGL3."""

from __future__ import annotations

import logging

from geo2stl.dem_adapters.base import BaseDemSource

logger = logging.getLogger(__name__)


class H5Source(BaseDemSource):
    id = "h5_local"
    label = "Local SRTM3 H5"
    provider = "local_h5"
    resolution_m = 90
    arcsec = 3
    note = "High-fidelity SRTM3 from local strm_data.h5 - best for regions < 15 km."

    def available(self):
        from geo2stl import dem_h5  # lazy: cycle geo2stl.dem_h5|geo2stl.dem_adapters.h5
        return bool(dem_h5._H5_SRTM_AVAILABLE), self.note

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        from geo2stl import dem  # lazy: cycle geo2stl.dem|geo2stl.dem_adapters.h5
        north, south, east, west = bbox
        try:
            return dem._fetch_h5_with_fallback(north, south, east, west, dim,
                                               api_key=api_key, notes=notes)
        except FileNotFoundError as exc:
            logger.warning(
                "h5_local DEM unavailable (%s); falling back to SRTMGL3 via OpenTopography", exc)
            return dem.fetch_opentopo_dem(north, south, east, west, demtype="SRTMGL3",
                                          api_key=api_key, dim=dim)


SOURCE = H5Source()
