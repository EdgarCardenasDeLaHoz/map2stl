"""
Terrain / elevation routes: DEM preview, water mask, raw DEM, merge, sources.

All heavy lifting is in core.dem and core.storage.cache; this module is a thin
HTTP adapter that parses requests, delegates, and formats responses.

The routes live in the ``_terrain`` subpackage (F-UNIFY splits), one module per
endpoint group; this file re-exports them so every import path keeps working.
All modules register on the one ``router`` defined in ``_terrain/_common.py``,
and the imports below fix the registration order (dem, layers, hydrology, vector, projection_preview).

Patch targets live where the code that uses them lives, so tests patch
``_terrain.dem`` / ``_terrain.layers`` / ``_terrain.hydrology`` / ``_terrain.vector``
(``TEST_MODE``, ``read_array_cache``, ``write_array_cache``, ``_fetch_dem``,
``_fetch_and_rasterize_*``, ``_hydrorivers_layers``), not this façade.
"""

from geo2stl.projections import (  # noqa: F401
    project_grid as _project_grid,
)
from geo2stl.projections import (  # noqa: F401
    project_water_arrays as _project_water_arrays,
)
from geo2stl.trails import TrailsUpstreamError  # noqa: F401

# isort: off
# Importing the modules registers their routes: keep this order (it is the route order).
from ._terrain import dem as _dem, layers as _layers, hydrology as _hydrology, vector as _vector  # noqa: F401
from ._terrain import projection_preview as _projection_preview  # noqa: F401
# isort: on
from ._terrain._common import (  # noqa: F401
    _dem_empty_warning,
    _layer_source_dim,
    logger,
    router,
)
from ._terrain.dem import get_terrain_dem  # noqa: F401
from ._terrain.hydrology import (  # noqa: F401
    _HYDRO_INFLIGHT,
    HYDRO_ORDER_BASE,
    HYDRO_ORDERS_VERSION,
    WATER_CODE,
    _hydrorivers_layers,
    _hydrorivers_payload,
    _print_payload_complete,
    _river_print_payload,
    get_terrain_hydrology,
)
from ._terrain.layers import (  # noqa: F401
    _satellite_payload,
    get_terrain_esa_land_cover,
    get_terrain_satellite,
    get_terrain_sources,
    get_terrain_water_mask,
)
from ._terrain.vector import (  # noqa: F401
    _TRAILS_INFLIGHT,
    TRAILS_MAX_DIAG_KM,
    get_terrain_borders,
    get_terrain_river_lines,
    get_terrain_trails,
)
