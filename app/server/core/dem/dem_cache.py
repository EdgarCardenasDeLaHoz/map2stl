"""
core/dem/dem_cache.py — The single definition of the DEM disk-cache key.

Why this module exists
----------------------
The saved-location render pipeline is split across two unrelated HTTP requests
joined only by this cache:

  * ``GET /api/terrain/dem`` fetches the DEM and *writes* the array to disk.
  * ``POST /api/export/start`` receives settings but not the array, and *reads*
    it back.

Both sides have to compute an identical key from the same settings. They used
to do that with two hand-maintained copies of the same dict literal and the
same set of defaults, and the copies drifted twice:

  * ``dim`` defaulted to 200 on the export side and 600 on the terrain side.
  * ``maintain_dimensions`` changed default on the terrain side (F-PROJ-DIMS)
    and the export side was kept in step only by a comment.

Each drift made every settings-only export miss the cache and fail with
"Missing DEM data". Both sides now call :func:`dem_cache_key`, so a future
change to the key is a single edit that cannot disagree with itself.

What is deliberately *not* in the key
-------------------------------------
``projection`` and ``clip_valid_region`` are applied per request, after the
cache read, so the raw grid is cached once per bbox and toggling a projection
is free. Do not add them.

What the projection *does* change is the size the raw grid is sampled at:
``dim`` is the longest side after projection (user decision 2026-10-13), so the
raw grid is :func:`geo2stl.projections.source_dim` on its longest side (759 px
for a 600 px cosine San Francisco). The key therefore stores that sampling size
(``sd``), not ``dim``: two projections that sample the same raw grid share an
entry, and a request can never be served a grid sampled for another size.
Pass ``projection`` in ``settings`` for that reason.
"""

from __future__ import annotations

import logging
from typing import Any, cast

from app.defaults import REGION_DEFAULTS, region_defaults
from app.server.core.storage.cache import make_cache_key
from geo2stl.geo import BBox
from geo2stl.projections import ProjectionType, source_dim

logger = logging.getLogger(__name__)

# Bump when the *meaning* of a cached entry changes, so stale entries written
# under the old interpretation are ignored rather than misread.
# v4 (2026-10-13): key holds the source sampling size, and every source path
# subtracts water (before, h5_local and OpenTopography grids ignored it).
# v5 (2026-10-14): h5_local fills tiles missing from the store from a fallback
# source (geo2stl.dem_h5::_fetch_h5_with_fallback); v4 h5_local entries held them as
# a flat 0 (Amazon: 51 of 63 tiles).
DEM_CACHE_SCHEMA_VERSION = 5

# The canonical default for every field in the key. Both the writer
# (routers/terrain.py) and the reader (core/export/export_params.py) resolve missing
# fields through here, so "absent" means the same thing on both sides.
def _dem_setting_defaults() -> dict[str, Any]:

    dem, proj = REGION_DEFAULTS["dem"], REGION_DEFAULTS["projection"]
    return {
        "dim": dem["dim"],
        # Placeholder only: an absent source resolves to geo2stl.dem.default_dem_source()
        # (see normalize_dem_settings), the same default the route uses.
        "dem_source": dem["dem_source"] or "COP_AWS",
        "depth_scale": dem["depth_scale"],
        "water_scale": dem["water_scale"],
        "subtract_water": dem["subtract_water"],
        "maintain_dimensions": proj["maintain_dimensions"],
        "show_sat": dem["show_sat"],
    }


DEM_SETTING_DEFAULTS: dict[str, Any] = _dem_setting_defaults()

# Short names used inside the hashed payload. Kept separate from the readable
# setting names so the on-disk key format is stable even if a setting is
# renamed in the API.
_KEY_ABBREV = {
    "dim": "dim",
    "dem_source": "src",
    "depth_scale": "ds",
    "water_scale": "ws",
    "subtract_water": "sw",
    "maintain_dimensions": "md",
    "show_sat": "sat",
}

_COERCE = {
    "dim": int,
    "dem_source": str,
    "depth_scale": float,
    "water_scale": float,
    "subtract_water": bool,
    "maintain_dimensions": bool,
    "show_sat": bool,
}


def default_source() -> str:
    """The DEM source an absent ``dem_source`` means: what ``/api/settings/default`` gives a
    new region (``defaults.region_defaults``)."""
    return region_defaults()["dem"]["dem_source"]


def normalize_dem_settings(settings: dict | None) -> dict[str, Any]:
    """Return every key-relevant DEM setting, defaulted and type-coerced.

    Accepts a partial dict (as sent by a client) and fills the gaps from
    :data:`DEM_SETTING_DEFAULTS`. Unknown keys are ignored, so callers can pass
    a whole settings blob without filtering it first.
    """
    src = settings or {}
    out: dict[str, Any] = {}
    for name, default in DEM_SETTING_DEFAULTS.items():
        if name == "dem_source":
            default = default_source()
        value = src.get(name, default)
        if value is None:
            value = default
        try:
            out[name] = _COERCE[name](value)
        except (TypeError, ValueError):
            logger.debug("dem setting %r=%r not coercible; using default %r",
                         name, value, default)
            out[name] = default
    return out


def dem_cache_key_bbox(bbox: BBox, settings: dict | None) -> str:
    """:func:`dem_cache_key` for a :class:`~geo2stl.geo.BBox` (same key)."""
    return dem_cache_key(bbox.north, bbox.south, bbox.east, bbox.west, settings)


def dem_cache_key(north: float, south: float, east: float, west: float,
                  settings: dict | None) -> str:
    """Return the disk-cache key for a DEM at ``bbox`` with ``settings``.

    This is the only place the key is built. ``settings`` may be partial; it is
    passed through :func:`normalize_dem_settings` first. ``settings["projection"]``
    (default ``"none"``) is read only to work out the sampling size ``sd``.
    """

    norm = normalize_dem_settings(settings)
    projection = cast(ProjectionType, str((settings or {}).get("projection") or "none"))
    payload = {"v": DEM_CACHE_SCHEMA_VERSION}
    payload.update({_KEY_ABBREV[name]: norm[name] for name in DEM_SETTING_DEFAULTS})
    payload["sd"] = source_dim(norm["dim"], (north, south, east, west), projection,
                               norm["maintain_dimensions"])
    return make_cache_key("dem", north, south, east, west, payload)
