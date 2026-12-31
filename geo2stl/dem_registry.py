"""
geo2stl/dem_registry.py - the one registry of DEM (elevation) sources (F-DEMSOURCES).

A ``DemSource`` describes one elevation source: its id, label, native resolution, whether it needs
a key, how it covers a box, whether it is usable now, and how to fetch it. ``DEM_SOURCES`` maps id
to source; the adapters in ``geo2stl.dem_adapters`` register the built-in ones when that package
is imported (``geo2stl.dem_sources`` does so). Layer sources (``water_esa``, the OSM rasters)
are not elevation sources and stay in ``geo2stl.dem_sources.register_layer_source``.

Dependency-free apart from numpy: no provider module is imported here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    import numpy as np

CoverageKind = Literal["global", "partial", "whole"]


@dataclass(frozen=True)
class Coverage:
    """How a source covers a box: ``global`` (everywhere), ``partial`` (only inside
    ``extents``) or ``whole`` (the box lies entirely inside them). ``extents`` are
    ``(north, south, east, west)`` rectangles for the client to draw; empty for global."""

    kind: CoverageKind
    extents: tuple[tuple[float, float, float, float], ...] = ()


class UnknownDemSource(KeyError):
    """No DEM source is registered under that id."""


@runtime_checkable
class DemSource(Protocol):
    id: str
    label: str
    provider: str
    resolution_m: float          # nominal native ground size, metres
    arcsec: float                # sample spacing, arc-seconds
    needs_key: bool              # OpenTopography only
    regional: bool               # beats global models where it covers the box
    cache_namespace: str | None  # must be declared in cache_registry.CACHES
    shared_base: bool            # served through shared_base_grid
    default_rank: int | None     # lower wins the default choice; None = never the default
    # A regional source also has ``covers_whole_box(n, s, e, w) -> bool`` and
    # ``relief_m(n, s, e, w) -> float`` (the default choice reads them), and, until the
    # ``REGIONAL_SOURCES`` view is retired (step 5), ``module``.

    def coverage(self, bbox) -> Coverage: ...

    def available(self) -> tuple[bool, str | None]:
        """(usable now, note for the user)."""
        ...

    def fetch(self, bbox, dim: int, *, api_key: str | None = None,
              notes: list[str] | None = None) -> np.ndarray:
        """Raw elevation in metres for *bbox* ``(north, south, east, west)``; no water."""
        ...


DEM_SOURCES: dict[str, DemSource] = {}


def register_dem_source(src: DemSource) -> DemSource:
    """Register *src* under ``src.id`` (replaces an existing one, so a module can reload)."""
    DEM_SOURCES[src.id] = src
    return src


def get_dem_source(source_id: str) -> DemSource:
    """The registered source for *source_id*; raises :class:`UnknownDemSource` (no silent
    fallback to ``local``)."""
    try:
        return DEM_SOURCES[source_id]
    except KeyError:
        raise UnknownDemSource(source_id) from None
