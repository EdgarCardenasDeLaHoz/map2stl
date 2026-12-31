"""The ``local`` source: the GeoTIFF tile store ``config.json``'s ``ocean_root`` points at."""

from __future__ import annotations

from geo2stl.dem_adapters.base import BaseDemSource


class LocalSource(BaseDemSource):
    id = "local"
    label = "Local tile store (GEBCO 2025)"
    provider = "local"
    resolution_m = 460
    arcsec = 15
    note = "Local tile store; usable only where it has tiles."

    def available(self):
        from geo2stl.tiles import get_tile_files  # lazy: patched geo2stl.tiles.get_tile_files
        return (True, self.note) if get_tile_files() else (False, "No local tiles found.")

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        from geo2stl import dem  # lazy: cycle geo2stl.dem|geo2stl.dem_adapters.local
        north, south, east, west = bbox
        # Explicitly no water subtraction: a merge layer is raw elevation.
        return dem.fetch_local_dem(north, south, east, west, dim, subtract_water=False)


SOURCE = LocalSource()
