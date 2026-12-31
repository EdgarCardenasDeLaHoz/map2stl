"""Defaults, valid-value sets and colour tables. Part of ``app.session.terrain_session`` (split by concern); the names are re-exported there."""

from __future__ import annotations

import logging
from pathlib import Path

from app.api_models.settings import DefaultSettings
from app.defaults import region_defaults
from geo2stl import dem_sources  # noqa: F401  (importing it registers the built-in DEM sources)
from geo2stl.dem_registry import DEM_SOURCES

logger = logging.getLogger("app.session.terrain_session")

_ALLOWED_HTTP_METHODS = {"get", "post", "put", "delete", "patch"}

#: OSM layer names settings['city']['layers'] may hold (city2stl/fetch.py::_layer_jobs).
CITY_LAYERS = ("buildings", "roads", "waterways", "pois", "walls", "towers", "churches",
               "fortifications", "green", "builtup", "railways", "lakes", "landcover")

# Paths relative to this file (app/session/ → app/ → map2stl/)
_MAP2STL_DIR = Path(__file__).parent.parent.parent.parent   # map2stl/ (app/session/_terrain_session/ -> app/session/ -> app/ -> map2stl/)
_VENV_PYTHON = Path.home() / ".venvs" / "map2stl" / "Scripts" / "python.exe"  # scripts/setup-venv.ps1

_SERVER_DEFAULTS: dict = {}   # base URL -> the server's settings dict, or None if it did not answer


def default_settings(base: str | None = None, timeout: float | tuple = (0.5, 2.0)) -> dict:
    """A fresh copy of the region settings defaults.

    The server owns them (``app/defaults.py``, F-DEFAULTS): with *base* (the
    server URL, e.g. ``http://127.0.0.1:9090``) they are read once per process from
    ``GET {base}/api/settings/default`` (*timeout*: connect, read) and remembered, a failed
    read too, so sessions do not retry. With no *base*, or no server answering, the module
    ``app.defaults.region_defaults`` is used (same values; ``dem.dem_source`` is
    then resolved at call time). Call ``default_settings.cache_clear()`` to read again.
    """
    import copy

    if base:
        if base not in _SERVER_DEFAULTS:
            got = None
            try:
                import requests

                resp = requests.get(f"{base}/api/settings/default", timeout=timeout)
                resp.raise_for_status()
                from ._base import _check  # lazy: cycle _base imports _constants
                body = _check(DefaultSettings, resp.json(), "GET /api/settings/default")
                got = body["settings"] or None
            except Exception as exc:  # no server yet, or not ours: use the module  # noqa: BLE001 reason: advisory read; the module defaults apply, logged
                logger.debug("default settings not read from %s (%s); using the module", base, exc)
            _SERVER_DEFAULTS[base] = got
        if _SERVER_DEFAULTS[base]:
            return copy.deepcopy(_SERVER_DEFAULTS[base])

    return region_defaults()


default_settings.cache_clear = _SERVER_DEFAULTS.clear  # type: ignore[attr-defined]

_VALID_PROJECTIONS = frozenset({
    "none", "cosine", "mercator", "equal_area",
    "equidistant", "lambert", "sinusoidal", "miller", "gall", "laea", "lcc",
})


def valid_dem_sources() -> frozenset:
    """Every registered DEM source id, read live so a source registered after import counts."""
    return frozenset(DEM_SOURCES)


_KNOWN_COLORMAPS = frozenset({
    "terrain", "viridis", "plasma", "magma", "inferno",
    "cividis", "gray", "ocean", "hot", "RdBu",
})

# ─────────────────────────────────────────────────────────────────────────────
# ESA WorldCover land-cover class colorization
# ─────────────────────────────────────────────────────────────────────────────
_ESA_CLASS_COLORS = {
    0:   (0,   50,  150),    # no data/ocean → dark blue
    10:  (34,  139, 34),   # tree cover → forest green
    20:  (107, 142, 35),   # shrubland → olive
    30:  (144, 238, 144),  # grassland → light green
    40:  (210, 180, 140),  # cropland → tan/wheat
    50:  (128, 128, 128),  # built-up → grey
    60:  (205, 175, 130),  # bare/sparse → sandy light brown
    70:  (240, 248, 255),  # snow/ice → alice blue-white
    80:  (30,  144, 255),  # water → bright dodge blue
    90:  (0,   206, 209),  # wetland → dark turquoise
    95:  (0,   100, 0),    # mangroves → dark green
    100: (188, 214, 182),  # moss → pale green
}

_ESA_CLASS_LABELS = {
    0:   ("Ocean/No data",  (0,   50,  150)),
    10: ("Tree cover",      (34,  139, 34)),
    20: ("Shrubland",       (107, 142, 35)),
    30: ("Grassland",       (144, 238, 144)),
    40: ("Cropland",        (210, 180, 140)),
    50: ("Built-up",        (128, 128, 128)),
    60: ("Bare/sparse",     (205, 175, 130)),
    70: ("Snow/ice",        (240, 248, 255)),
    80: ("Water",           (30,  144, 255)),
    90: ("Wetland",         (0,   206, 209)),
    95: ("Mangroves",       (0,   100, 0)),
    100: ("Moss/lichen",    (188, 214, 182)),
}

# ─────────────────────────────────────────────────────────────────────────────
# City layer visualization colors
# ─────────────────────────────────────────────────────────────────────────────
_CITY_LAYER_COLORS = {
    "waterways": (30,  144, 255),   # dodger blue
    "roads":     (180, 180, 180),   # light grey
    "walls":     (160,  80, 200),   # purple
    "buildings": (220,  80,  40),   # red-orange
}
