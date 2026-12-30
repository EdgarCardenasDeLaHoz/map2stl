"""Azimuthal and conic projections (laea, lcc).

Split out of geo2stl/projections.py.
"""

import numpy as np
from scipy import ndimage

from geo2stl.proj.cylindrical import _project_equidistant

# Neither has a rectangular outline, so (like sinusoidal) the output raster is the
# bounding rectangle of the projected bbox and pixels outside the bbox are filled.
# Pixel (row i, col j) of an (m, n) output sits at
#     x = x0 + j / (n - 1) * (x1 - x0),   y = y1 - i / (m - 1) * (y1 - y0)
# on the unit sphere, north up. graticule.js (geoAtFrac, projectedFrac) mirrors this.

_CONIC_AZIMUTHAL = ('laea', 'lcc')
#: Boundary samples per bbox edge when measuring the projected extent.
_EXTENT_SAMPLES = 1001
_MAX_LAT = 89.9


def lcc_parameters(bbox: tuple[float, float, float, float]) -> tuple[float, float] | None:
    """Standard parallels ``(lat1, lat2)`` in degrees for the Lambert Conformal Conic:
    south + span/6 and north - span/6. None when the cone is undefined, in which case
    ``lcc`` behaves like ``equidistant`` (same shape, same sampling): the bbox straddles
    the equator (south < 0 < north, the cone would flip hemisphere) or the two parallels
    coincide within 1e-6 degrees.
    """
    north, south = float(bbox[0]), float(bbox[1])
    if south < 0.0 < north:
        return None
    span = north - south
    lat1, lat2 = south + span / 6.0, north - span / 6.0
    if abs(lat2 - lat1) < 1e-6:
        return None
    return (max(-_MAX_LAT, min(_MAX_LAT, lat1)),
            max(-_MAX_LAT, min(_MAX_LAT, lat2)))


def _tan_half(phi):
    return np.tan(np.pi / 4 + phi / 2)


class _ConicAzimuthalModel:
    """Forward/inverse of a spherical LAEA or LCC (unit sphere) plus the projected
    extent ``(x0, x1, y0, y1)`` of the bbox. Angles in degrees at the interface."""

    def __init__(self, bbox: tuple[float, float, float, float], projection: str):
        north, south, east, west = (float(v) for v in bbox)
        self.projection = projection
        self.lat0 = np.radians((north + south) / 2.0)
        self.lon0 = np.radians((east + west) / 2.0)
        if projection == 'laea':
            self.forward, self.inverse = self._laea_forward, self._laea_inverse
        else:
            lat1, lat2 = lcc_parameters(bbox)
            p1, p2 = np.radians(lat1), np.radians(lat2)
            self.n = np.log(np.cos(p1) / np.cos(p2)) / np.log(_tan_half(p2) / _tan_half(p1))
            self.F = np.cos(p1) * _tan_half(p1) ** self.n / self.n
            self.rho0 = self.F / _tan_half(self.lat0) ** self.n
            self.forward, self.inverse = self._lcc_forward, self._lcc_inverse
        # Extent from the bbox boundary (the extremes of both projections lie on it).
        ts = np.linspace(0.0, 1.0, _EXTENT_SAMPLES)
        lats = np.concatenate([south + ts * (north - south), south + ts * (north - south),
                               np.full_like(ts, north), np.full_like(ts, south)])
        lons = np.concatenate([np.full_like(ts, west), np.full_like(ts, east),
                               west + ts * (east - west), west + ts * (east - west)])
        x, y = self.forward(lats, lons)
        self.extents = (float(x.min()), float(x.max()), float(y.min()), float(y.max()))

    # -- LAEA (Snyder 24-2 .. 24-5, sphere) ------------------------------------
    def _laea_forward(self, lat, lon):
        phi, dl = np.radians(lat), np.radians(lon) - self.lon0
        s0, c0 = np.sin(self.lat0), np.cos(self.lat0)
        k = np.sqrt(2.0 / (1.0 + s0 * np.sin(phi) + c0 * np.cos(phi) * np.cos(dl)))
        return (k * np.cos(phi) * np.sin(dl),
                k * (c0 * np.sin(phi) - s0 * np.cos(phi) * np.cos(dl)))

    def _laea_inverse(self, x, y):
        """(lat, lon) in degrees; NaN outside the sphere (rho > 2)."""
        rho = np.hypot(x, y)
        ok = rho <= 2.0
        c = 2.0 * np.arcsin(np.where(ok, rho / 2.0, 0.0))
        s0, c0 = np.sin(self.lat0), np.cos(self.lat0)
        safe = np.where(rho > 1e-15, rho, 1.0)
        sin_phi = np.cos(c) * s0 + np.where(rho > 1e-15, y * np.sin(c) * c0 / safe, 0.0)
        lat = np.arcsin(np.clip(sin_phi, -1.0, 1.0))
        lon = self.lon0 + np.arctan2(x * np.sin(c),
                                     rho * c0 * np.cos(c) - y * s0 * np.sin(c))
        lat, lon = np.degrees(lat), np.degrees(lon)
        return np.where(ok, lat, np.nan), np.where(ok, lon, np.nan)

    # -- LCC (Snyder 15-1 .. 15-11, sphere) --------------------------------------
    def _lcc_forward(self, lat, lon):
        phi = np.radians(np.clip(lat, -_MAX_LAT, _MAX_LAT))
        rho = self.F / _tan_half(phi) ** self.n
        theta = self.n * (np.radians(lon) - self.lon0)
        return rho * np.sin(theta), self.rho0 - rho * np.cos(theta)

    def _lcc_inverse(self, x, y):
        sgn = np.sign(self.n)
        dy = self.rho0 - y
        rho = sgn * np.hypot(x, dy)
        theta = np.arctan2(sgn * x, sgn * dy)
        with np.errstate(divide='ignore', invalid='ignore'):
            lat = 2.0 * np.arctan((self.F / rho) ** (1.0 / self.n)) - np.pi / 2
        lon = self.lon0 + theta / self.n
        return np.degrees(lat), np.degrees(lon)


_MODEL_CACHE: dict = {}


def _conic_azimuthal_model(bbox: tuple[float, float, float, float],
                           projection: str) -> _ConicAzimuthalModel:
    key = (tuple(float(v) for v in bbox), projection)
    model = _MODEL_CACHE.get(key)
    if model is None:
        if len(_MODEL_CACHE) > 64:
            _MODEL_CACHE.clear()
        model = _MODEL_CACHE[key] = _ConicAzimuthalModel(key[0], projection)
    return model


def projected_fraction(bbox: tuple[float, float, float, float], projection: str,
                       lat, lon):
    """Where ``(lat, lon)`` lands in the ``laea`` / ``lcc`` raster, as fractions
    ``(fx, fy)`` of its width and height (x 0 = west edge, y 0 = north edge)."""
    model = _conic_azimuthal_model(tuple(bbox), projection)
    x0, x1, y0, y1 = model.extents
    x, y = model.forward(np.asarray(lat, dtype=np.float64), np.asarray(lon, dtype=np.float64))
    return (x - x0) / (x1 - x0), (y1 - y) / (y1 - y0)


def _project_conic_azimuthal(
    mat: np.ndarray,
    bbox: tuple[float, float, float, float],
    projection: str,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """Lambert Azimuthal Equal-Area (``laea``) or Lambert Conformal Conic (``lcc``).

    Spherical formulas; the centre (lat0, lon0) is the bbox centre, so it works anywhere.
    Each output pixel is inverse-projected to lat/lon and the input sampled there
    (bilinear, or nearest for ``order=0``); pixels outside the bbox get ``fill_value``.
    ``lcc`` falls back to ``equidistant`` when :func:`lcc_parameters` is None.
    """
    if projection == 'lcc' and lcc_parameters(bbox) is None:
        metadata['lcc_fallback'] = 'equidistant'
        return _project_equidistant(mat, bbox, maintain_dimensions, fill_value,
                                    metadata, order=order, out_shape=out_shape)
    north, south, east, west = bbox
    m, n = mat.shape
    model = _conic_azimuthal_model(tuple(bbox), projection)
    x0, x1, y0, y1 = model.extents

    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        aspect = (x1 - x0) / (y1 - y0) if y1 > y0 else 1.0
        out_m = m
        out_n = max(1, int(round(m * aspect)))
        if out_shape:
            out_m, out_n = out_shape

    xs = np.linspace(x0, x1, out_n) if out_n > 1 else np.array([(x0 + x1) / 2])
    ys = np.linspace(y1, y0, out_m) if out_m > 1 else np.array([(y0 + y1) / 2])
    lat, lon = model.inverse(xs[None, :], ys[:, None])      # (out_m, out_n)

    eps_lat, eps_lon = 1e-6 * (north - south), 1e-6 * (east - west)
    with np.errstate(invalid='ignore'):
        valid = ((lat >= south - eps_lat) & (lat <= north + eps_lat)
                 & (lon >= west - eps_lon) & (lon <= east + eps_lon))   # NaN is False
    row_px = np.clip((north - np.where(valid, lat, north)) / (north - south) * (m - 1), 0, m - 1)
    col_px = np.clip((np.where(valid, lon, west) - west) / (east - west) * (n - 1), 0, n - 1)

    result = ndimage.map_coordinates(np.asarray(mat, dtype=np.float64), [row_px, col_px],
                                     order=order, mode='nearest')
    result[~valid] = fill_value

    metadata['output_shape'] = (out_m, out_n)
    metadata['projected_extent'] = model.extents
    metadata['center_lat'] = float(np.degrees(model.lat0))
    metadata['center_lon'] = float(np.degrees(model.lon0))
    return result, metadata
