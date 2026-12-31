"""The ``COP_AWS`` source: Copernicus DEM 30/90 m from AWS Open Data, no key."""

from __future__ import annotations

from geo2stl import copernicus_aws as _cop
from geo2stl.dem_adapters.base import BaseDemSource


class CopernicusAwsSource(BaseDemSource):
    id = _cop.SOURCE_ID
    label = _cop.LABEL
    provider = "AWS Open Data"
    resolution_m = _cop.RESOLUTION_M
    arcsec = 1
    note = _cop.NOTE
    shared_base = True
    cache_namespace = "copernicus_aws"
    default_rank = 1

    def fallback_note(self, bbox) -> str | None:
        """User-facing note when *bbox* is over the tile cap and a coarser source is used."""
        from geo2stl import dem  # lazy: cycle geo2stl.dem|geo2stl.dem_adapters.copernicus_aws
        return dem.copernicus_fallback_note(*bbox)

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        from geo2stl import dem  # lazy: cycle geo2stl.dem|geo2stl.dem_adapters.copernicus_aws
        north, south, east, west = bbox
        return dem._fetch_copernicus_aws(north, south, east, west, dim, api_key=api_key,
                                         notes=notes)


SOURCE = CopernicusAwsSource()
