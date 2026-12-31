"""Shared names of the projection modules: the projection type and the Earth radius.

Every ``geo2stl.proj`` module imports these from here, never from ``geo2stl.projections``
(the entry imports them, so the other way round would be a cycle).
"""

from typing import Literal

from geo2stl.geo import EARTH_RADIUS_M

ProjectionType = Literal['none', 'cosine', 'mercator',
                         'equidistant', 'lambert', 'equal_area', 'sinusoidal',
                         'miller', 'gall', 'laea', 'lcc']

# Earth's radius in meters
EARTH_RADIUS = EARTH_RADIUS_M
