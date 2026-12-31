"""The OpenTopography global DEMs: one source per ``OPENTOPO_DATASETS`` key."""

from __future__ import annotations

from geo2stl import opentopo
from geo2stl.dem_adapters.base import BaseDemSource


class OpenTopoSource(BaseDemSource):
    provider = "OpenTopography"
    needs_key = True
    shared_base = True
    cache_namespace = "opentopo"

    def __init__(self, demtype: str, info: dict) -> None:
        self.id = demtype
        self.label = info["label"]
        self.resolution_m = info["resolution_m"]
        self.arcsec = info["arcsec"]
        self.default_rank = 0 if demtype == "SRTMGL1" else None
        self.lat_range = info.get("lat_range")

    def available(self):
        has_key = bool(opentopo.get_api_key())
        return has_key, None if has_key else "Add an API key in the Keys panel to enable."

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        from geo2stl import dem  # lazy: cycle geo2stl.dem|geo2stl.dem_adapters.opentopo
        north, south, east, west = bbox
        return dem.fetch_opentopo_dem(north, south, east, west, demtype=self.id,
                                      api_key=api_key, dim=dim)


SOURCES: dict[str, OpenTopoSource] = {
    demtype: OpenTopoSource(demtype, info) for demtype, info in opentopo.OPENTOPO_DATASETS.items()}
