"""Projection catalogue and the expected aspect ratio of a projected bbox.

Split out of geo2stl/projections.py.
"""

import numpy as np

from geo2stl.geo import NSEW
from geo2stl.proj._base import ProjectionType
from geo2stl.proj.conic import _CONIC_AZIMUTHAL, _conic_azimuthal_model, lcc_parameters
from geo2stl.proj.cylindrical import _X_SCALE, _gall_y, _miller_y


def get_projection_info() -> dict:
    """Return information about available projections."""
    return {
        'none': {
            'name': 'None (Plate Carrée)',
            'description': 'No projection applied. Raw lat/lon grid. Fast but distorted at high latitudes.',
            'preserves': 'Nothing specific',
            'best_for': 'Equatorial regions, quick previews'
        },
        'cosine': {
            'name': 'Cosine Correction',
            'description': 'Simple horizontal scaling by cos(latitude). Reduces width distortion.',
            'preserves': 'Approximate local scale',
            'best_for': 'General purpose, moderate latitudes'
        },
        'mercator': {
            'name': 'Web Mercator',
            'description': 'Conformal cylindrical projection. Preserves shapes locally.',
            'preserves': 'Angles and local shapes',
            'best_for': 'Navigation, web maps, any latitude except poles'
        },
        'equidistant': {
            'name': 'Equidistant Cylindrical',
            'description': 'Simple projection preserving distances along meridians.',
            'preserves': 'Distances along meridians',
            'best_for': 'Measuring north-south distances'
        },
        'lambert': {
            'name': 'Lambert Equal-Area',
            'description': 'Cylindrical equal-area projection. Preserves relative areas.',
            'preserves': 'Area',
            'best_for': 'Comparing region sizes, thematic maps'
        },
        'equal_area': {
            'name': 'Cylindrical Equal-Area (centred)',
            'description': 'Equal-area cylinder with its true-scale line through the middle of the region.',
            'preserves': 'Area',
            'best_for': 'Mid-latitude regions where Lambert cylindrical looks too stretched'
        },
        'sinusoidal': {
            'name': 'Sinusoidal',
            'description': 'Pseudocylindrical equal-area. Good for single continents.',
            'preserves': 'Area',
            'best_for': 'Continental maps, Africa, South America'
        },
        'miller': {
            'name': 'Miller Cylindrical',
            'description': 'Compromise cylindrical. Mercator-like shapes with less polar exaggeration.',
            'preserves': 'Compromise (no property exactly)',
            'best_for': 'World/whole-region maps wanting a balanced look'
        },
        'gall': {
            'name': 'Gall Stereographic',
            'description': 'Compromise cylindrical. Moderate shape and area distortion.',
            'preserves': 'Compromise (no property exactly)',
            'best_for': 'General world maps, balanced distortion'
        },
        'laea': {
            'name': 'Lambert Azimuthal Equal-Area',
            'description': 'Azimuthal equal-area centred on the region; meridians lean only gradually.',
            'preserves': 'Area',
            'best_for': 'Continents and large regions (the EU standard, EPSG:3035)'
        },
        'lcc': {
            'name': 'Lambert Conformal Conic',
            'description': 'Conic conformal; preserves local shapes (equidistant cylindrical across the equator).',
            'preserves': 'Angles and local shapes',
            'best_for': 'Mid-latitude regions wider than tall'
        }
    }


def expected_aspect_ratio(bbox: NSEW,
                          projection: ProjectionType,
                          input_shape: tuple[int, int] | None = None) -> float:
    """Return the width/height aspect ratio a *true* (non-dimension-preserving)
    projection of this bbox should produce.

    This is the single source of truth for "what shape should this
    projection produce" — both the per-projection ``False``-branch sizing
    code and :func:`verify_layer_alignment` (and tests) derive from the same
    formula here, so there is no way for the two to drift apart.

    ``input_shape`` (rows, cols) is required for ``'none'`` and ``'cosine'``:
    unlike the other projections (which resample onto a canonical
    lat/lon-independent frame, so their output aspect ratio depends only on
    the bbox), 'none' is the identity transform and 'cosine' scales relative
    to whatever pixel grid it's handed — their output aspect ratio depends
    on the *input's* pixel aspect ratio, not just the bbox. When omitted,
    assumes the input has the "raw equal-angle" pixel aspect ratio that the
    live DEM-fetch pipeline always produces (degrees-per-pixel equal in lat
    and lon — see geo2stl/dem.py's make_dem_image, which sizes `dim` off
    max(h,w) from equal-angle SRTM tiles).

    Note: this is an ASPECT RATIO (unitless), not a pixel count. Two layers
    fetched at different resolutions (e.g. DEM at 600px, water mask at
    300px) are correctly aligned as long as their aspect ratios match —
    matching pixel counts is not required and not checked here.
    """
    north, south, east, west = bbox
    if projection == 'none':
        # Identity transform: output aspect ratio == input pixel aspect ratio.
        if input_shape is not None:
            m, n = input_shape
            return n / m if m else 1.0
        return (east - west) / (north - south) if (north - south) else 1.0
    if projection == 'cosine':
        # Narrows input pixel width by cos(mid_lat) relative to the input's
        # OWN aspect ratio (see _project_cosine) — not a fixed bbox-derived
        # target the way mercator/lambert/equidistant are.
        cos_mid = np.cos(np.radians((north + south) / 2))
        if input_shape is not None:
            m, n = input_shape
            in_ratio = n / m if m else 1.0
        else:
            in_ratio = (east - west) / (north - south) if (north - south) else 1.0
        return in_ratio * cos_mid
    if projection == 'equidistant':
        cos_std = np.cos(np.radians((north + south) / 2))
        lon_range = (east - west) * cos_std
        lat_range = north - south
        return lon_range / lat_range if lat_range else 1.0
    if projection == 'mercator':
        max_lat = 85.0
        n_c, s_c = min(north, max_lat), max(south, -max_lat)
        def y(lat):
            return np.log(np.tan(np.pi / 4 + np.radians(np.clip(lat, -max_lat, max_lat)) / 2))
        merc_height = abs(y(n_c) - y(s_c))
        merc_width = np.radians(east - west)
        return merc_width / merc_height if merc_height else 1.0
    if projection == 'lambert':
        def y(lat):
            return np.sin(np.radians(lat))
        lam_height = abs(y(north) - y(south))
        lam_width = np.radians(east - west)
        return lam_width / lam_height if lam_height else 1.0
    if projection == 'equal_area':
        cos_s = np.cos(np.radians((north + south) / 2))
        height = abs(np.sin(np.radians(north)) - np.sin(np.radians(south))) / cos_s
        width = np.radians(east - west) * cos_s
        return width / height if height else 1.0
    if projection == 'sinusoidal':
        widest_cos = max(abs(np.cos(np.radians(north))), abs(np.cos(np.radians(south))))
        lat_height = np.radians(north - south) or 1.0
        proj_width = np.radians(east - west) * widest_cos
        return proj_width / lat_height
    if projection in ('miller', 'gall'):
        y_of_lat = _miller_y if projection == 'miller' else _gall_y
        y_n = float(y_of_lat(np.array([north]))[0])
        y_s = float(y_of_lat(np.array([south]))[0])
        proj_height = abs(y_n - y_s)
        proj_width = np.radians(east - west) * _X_SCALE[projection]
        return proj_width / proj_height if proj_height else 1.0
    if projection in _CONIC_AZIMUTHAL:
        if projection == 'lcc' and lcc_parameters(bbox) is None:
            return expected_aspect_ratio(bbox, 'equidistant', input_shape)
        x0, x1, y0, y1 = _conic_azimuthal_model(tuple(bbox), projection).extents
        return (x1 - x0) / (y1 - y0) if y1 > y0 else 1.0
    raise ValueError(f"Unknown projection: {projection}")
