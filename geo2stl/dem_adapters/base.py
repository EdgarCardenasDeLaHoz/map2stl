"""Shared defaults for the built-in DEM source adapters."""

from __future__ import annotations

from geo2stl.dem_registry import Coverage


class BaseDemSource:
    """Defaults of the ``DemSource`` protocol: a global, keyless, uncached source."""

    id: str
    label: str
    provider: str
    resolution_m: float
    arcsec: float
    needs_key = False
    regional = False
    cache_namespace: str | None = None
    shared_base = False
    default_rank: int | None = None
    note: str | None = None
    #: (south, north) degrees the data spans, for a source that stops short of the poles; None = global.
    lat_range: tuple[float, float] | None = None

    def coverage(self, bbox) -> Coverage:
        return Coverage("global")

    def available(self) -> tuple[bool, str | None]:
        return True, self.note

    def fetch(self, bbox, dim, *, api_key=None, notes=None):
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<DemSource {self.id}>"
