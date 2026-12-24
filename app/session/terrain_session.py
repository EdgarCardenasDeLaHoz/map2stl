"""
terrain_session.py — Python object wrapping the full API_Terrain pipeline.

Usage:
    from terrain_session import TerrainSession

    # Explicit steps
    s = TerrainSession()
    s.start()
    s.select("WestAmerica")
    s.settings["split"]["split_rows"] = 4
    s.fetch_dem()
    s.show_dem()
    s.export_puzzle()
    s.verify()
    s.stop()

    # Context manager + run_all
    with TerrainSession().start() as s:
        s.select("WestAmerica")
        s.run_all()

The class is assembled from mixins in the ``_terrain_session`` subpackage (one module per
concern: ``_base``, ``_lifecycle``, ``_validation``, ``_regions``, ``_grid``, ``_fetch``,
``_export``, ``_heights``, ``_roof_ml``, ``_stl``); this file keeps ``__init__`` and the settings
properties and re-exports every name that used to live here. ``requests`` is used in ``_base``,
``_lifecycle`` and ``_fetch``: a test that fakes it patches those modules.
"""

from __future__ import annotations

import copy
import logging
import subprocess
from pathlib import Path

import numpy as np

from ._terrain_session._base import _BaseMixin
from ._terrain_session._constants import (  # noqa: F401
    _ALLOWED_HTTP_METHODS,
    _CITY_LAYER_COLORS,
    _DEFAULT_SETTINGS,
    _ESA_CLASS_COLORS,
    _ESA_CLASS_LABELS,
    _KNOWN_COLORMAPS,
    _MAP2STL_DIR,
    _VALID_DEM_SOURCES,
    _VALID_PROJECTIONS,
    _VENV_PYTHON,
    CITY_LAYERS,
)
from ._terrain_session._export import _ExportMixin
from ._terrain_session._fetch import _FetchMixin
from ._terrain_session._grid import _GridMixin
from ._terrain_session._heights import _HeightsMixin
from ._terrain_session._lifecycle import (
    _kill_tree,  # noqa: F401
    _LifecycleMixin,
)
from ._terrain_session._regions import _RegionsMixin
from ._terrain_session._roof_ml import _RoofMLMixin
from ._terrain_session._stl import _StlMixin
from ._terrain_session._validation import _ValidationMixin

logger = logging.getLogger(__name__)


class TerrainSession(
    _BaseMixin,
    _LifecycleMixin,
    _ValidationMixin,
    _RegionsMixin,
    _GridMixin,
    _FetchMixin,
    _ExportMixin,
    _HeightsMixin,
    _RoofMLMixin,
    _StlMixin,
):
    """Wrap the map2stl HTTP API as a single Python object.

    This is the main Python SDK used by the notebooks. For a faster map of how
    these methods relate to the server, see docs/reference/sdk.md and docs/reference/api.md.
    """

    def __init__(self, port: int = 9090):
        self._port = port
        self._base = f"http://127.0.0.1:{port}"
        self._server_proc: subprocess.Popen | None = None

        self.region_name: str | None = None
        self.bbox: dict = {}
        self.settings: dict = copy.deepcopy(_DEFAULT_SETTINGS)
        self.dem: dict | None = None
        self.puzzle_path: Path | None = None
        # binary water mask response dict
        self.water_mask: dict | None = None
        # raw ESA land-cover class response dict
        self.esa_landcover: dict | None = None
        self.satellite: str | None = None
        self.city_data: dict | None = None
        # True once a session method has edited the building tags in place.
        # The export normally lets the server resolve buildings from its own
        # OSM cache; local edits only reach the mesh if they are sent along.
        self._buildings_dirty: bool = False
        self.city_raster: dict | None = None
        # Merged building height raster (HeightResult dataclass)
        self.building_heights = None
        # STL-imported heightmap + mask (set by load_stl())
        self.stl_heightmap: np.ndarray | None = None
        self.stl_mask: np.ndarray | None = None
        # IDW/nearest-infilled complete heightmap (set by infill_heights())
        self.infilled_heights: np.ndarray | None = None
        # Natural Earth hydrology (rivers, lakes, coastlines)
        self.hydrology: dict | None = None

    # Settings convenience properties for reduced verbosity
    @property
    def dem_settings(self) -> dict:
        """Quick access to self.settings['dem']."""
        return self.settings["dem"]

    @property
    def view_settings(self) -> dict:
        """Quick access to self.settings['view']."""
        return self.settings["view"]

    @property
    def export_settings(self) -> dict:
        """Quick access to self.settings['export']."""
        return self.settings["export"]

    @property
    def city_settings(self) -> dict:
        """Quick access to self.settings['city']."""
        return self.settings["city"]

    @property
    def water_settings(self) -> dict:
        """Quick access to self.settings['water']."""
        return self.settings["water"]
