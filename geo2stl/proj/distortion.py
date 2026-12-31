"""How much each projection distorts a bounding box (F-PROJCOMPARE).

Every projection ``geo2stl.projections.project_coordinates`` offers is a forward map from
(lat, lon) to plane coordinates on the unit sphere. The numerical Jacobian of that map over the
box gives, per point, the two principal scale factors ``s1 >= s2`` (1 = true scale) and the area
factor ``det`` (1 = true area):

- ``scale_error_max`` = max over the box of ``max(|s1 - 1|, |s2 - 1|)``
- ``area_error_max``  = max over the box of ``|det - 1|``

Both are fractions (Mercator at 60 degrees has area factor 4, so an area error of 3.0). The forward
formulas here mirror the raster code in ``cylindrical.py`` and ``conic.py``; the extent of the
projected box is the raster's width and height, so ``aspect`` agrees with
``info.expected_aspect_ratio`` (a test holds the two together).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from geo2stl.geo import NSEW
from geo2stl.proj._base import ProjectionType
from geo2stl.proj.conic import _conic_azimuthal_model, lcc_parameters
from geo2stl.proj.cylindrical import _X_SCALE, _gall_y, _miller_y

Forward = Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]

#: Finite-difference step in degrees; the grid is rows x columns of sample points over the box.
_STEP_DEG = 1e-5
_GRID = (60, 90)
_EDGE_SAMPLES = 400


@dataclass(frozen=True)
class Distortion:
    """Distortion of one projection over one box; ``width``/``height`` are the projected box on
    the unit sphere (multiply by the Earth radius for metres)."""

    scale_error_max: float
    area_error_max: float
    width: float
    height: float

    @property
    def aspect(self) -> float:
        """Projected width / height."""
        return self.width / self.height if self.height else 1.0


def _effective(bbox: NSEW, projection: ProjectionType) -> ProjectionType:
    """``lcc`` falls back to ``equidistant`` when the cone is undefined (as the raster code does)."""
    if projection == 'lcc' and lcc_parameters(bbox) is None:
        return 'equidistant'
    return projection


def forward_fn(bbox: NSEW, projection: ProjectionType) -> Forward:
    """``f(lat_deg, lon_deg) -> (x, y)`` on the unit sphere, y up, for *projection* over *bbox*."""
    north, south, east, west = bbox
    projection = _effective(bbox, projection)
    phi0 = np.radians((north + south) / 2)
    lam0 = np.radians((east + west) / 2)
    cos0 = float(np.cos(phi0))

    def lam(lon):
        return np.radians(lon) - lam0

    if projection == 'none':
        return lambda lat, lon: (lam(lon), np.radians(lat))
    if projection in ('cosine', 'equidistant'):
        return lambda lat, lon: (lam(lon) * cos0, np.radians(lat))
    if projection == 'mercator':
        def mercator(lat, lon):
            phi = np.radians(np.clip(lat, -85.0, 85.0))
            return lam(lon), np.log(np.tan(np.pi / 4 + phi / 2))
        return mercator
    if projection == 'lambert':
        return lambda lat, lon: (lam(lon), np.sin(np.radians(lat)))
    if projection == 'equal_area':
        return lambda lat, lon: (lam(lon) * cos0, np.sin(np.radians(lat)) / cos0)
    if projection == 'sinusoidal':
        return lambda lat, lon: (lam(lon) * np.cos(np.radians(lat)), np.radians(lat))
    if projection == 'miller':
        return lambda lat, lon: (lam(lon) * _X_SCALE['miller'], _miller_y(lat))
    if projection == 'gall':
        return lambda lat, lon: (lam(lon) * _X_SCALE['gall'], _gall_y(lat))
    if projection in ('laea', 'lcc'):
        model = _conic_azimuthal_model(bbox, projection)
        return model.forward
    raise ValueError(f"Unknown projection: {projection}")


def _extent(forward: Forward, bbox: NSEW) -> tuple[float, float]:
    """Width and height of the projected box: the bounding rectangle of its four edges."""
    north, south, east, west = bbox
    lat = np.linspace(south, north, _EDGE_SAMPLES)
    lon = np.linspace(west, east, _EDGE_SAMPLES)
    edges_lat = np.concatenate([lat, lat, np.full_like(lon, north), np.full_like(lon, south)])
    edges_lon = np.concatenate([np.full_like(lat, west), np.full_like(lat, east), lon, lon])
    x, y = forward(edges_lat, edges_lon)
    x, y = np.asarray(x, float), np.asarray(y, float)
    return float(np.nanmax(x) - np.nanmin(x)), float(np.nanmax(y) - np.nanmin(y))


def distortion(bbox: NSEW, projection: ProjectionType) -> Distortion:
    """Maximum scale and area error of *projection* over *bbox*, and the projected extent."""
    north, south, east, west = bbox
    forward = forward_fn(bbox, projection)
    lat, lon = np.meshgrid(np.linspace(south, north, _GRID[0]),
                           np.linspace(west, east, _GRID[1]), indexing='ij')
    d = _STEP_DEG

    def at(dlat, dlon):
        x, y = forward(lat + dlat, lon + dlon)
        return np.asarray(x, float), np.asarray(y, float)

    x_e, y_e = at(0, d)
    x_w, y_w = at(0, -d)
    x_n, y_n = at(d, 0)
    x_s, y_s = at(-d, 0)
    step = np.radians(2 * d)
    cos_lat = np.cos(np.radians(lat))
    # Columns of the Jacobian against unit east and north vectors on the sphere.
    a = (x_e - x_w) / (step * cos_lat)
    b = (x_n - x_s) / step
    c = (y_e - y_w) / (step * cos_lat)
    e = (y_n - y_s) / step
    trace = a * a + b * b + c * c + e * e
    det = a * e - b * c
    disc = np.sqrt(np.maximum(trace * trace - 4 * det * det, 0.0))
    s_max = np.sqrt((trace + disc) / 2)
    s_min = np.sqrt(np.maximum((trace - disc) / 2, 0.0))
    scale_err = np.maximum(np.abs(s_max - 1), np.abs(s_min - 1))
    area_err = np.abs(np.abs(det) - 1)
    width, height = _extent(forward, bbox)
    return Distortion(float(np.nanmax(scale_err)), float(np.nanmax(area_err)), width, height)
