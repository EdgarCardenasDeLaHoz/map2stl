"""The ``IDEE_MDT`` source: Spain's lidar ground model, 5 m (regional)."""

from __future__ import annotations

from geo2stl import idee_mdt as _idee
from geo2stl.dem_adapters.base import BaseDemSource
from geo2stl.dem_registry import Coverage


class IdeeMdtSource(BaseDemSource):
    id = _idee.SOURCE_ID
    label = _idee.LABEL
    provider = "IDEE"
    resolution_m = _idee.RESOLUTION_M
    arcsec = _idee.ARCSEC
    note = _idee.NOTE
    regional = True
    cache_namespace = "idee_mdt"
    #: The module itself: ``geo2stl.dem_sources.REGIONAL_SOURCES`` still holds modules
    #: (``SOURCE_ID``, ``RESOLUTION_M``, ``covers_whole_box``, ``relief_m``) until step 3.
    module = _idee

    def coverage(self, bbox) -> Coverage:
        whole = bbox is not None and _idee.covers_whole_box(*bbox)
        return Coverage("whole" if whole else "partial", tuple(_idee.EXTENTS))

    def covers_whole_box(self, north, south, east, west) -> bool:
        return _idee.covers_whole_box(north, south, east, west)

    def relief_m(self, north, south, east, west) -> float:
        return _idee.relief_m(north, south, east, west)

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        north, south, east, west = bbox
        return _idee.fetch_idee_mdt(north, south, east, west, dim)


SOURCE = IdeeMdtSource()
