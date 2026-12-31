"""
Map Projections for 3D Terrain Models

This module provides various map projections to transform geographic coordinates
(latitude/longitude) into 2D planar coordinates suitable for 3D printing or display.

Projections available:
- none: No projection, keep raw lat/lon grid (Plate Carrée / Equirectangular)
- cosine: Simple cosine latitude correction (original proj_map_geo_to_2D behavior)
- mercator: Web Mercator projection (conformal, preserves angles)
- equidistant: Equidistant Cylindrical (preserves distances along meridians)
- lambert: Lambert Cylindrical Equal-Area (preserves area)
- equal_area: cylindrical equal-area, standard parallel at the box centre (preserves area)
- sinusoidal: Sinusoidal projection (equal-area, good for continents)
- laea: Lambert Azimuthal Equal-Area (spherical), centred on the bbox centre
- lcc: Lambert Conformal Conic (spherical), standard parallels at 1/6 and 5/6 of the
  latitude span; falls back to ``equidistant`` when the bbox straddles the equator

Size rule (user decision 2026-10-13): a requested ``dim`` is the longest side of
the grid *after* projection. :func:`source_dim` is the one place that turns ``dim``
into the plate-carree sampling size (large enough that projecting it never
upscales), :func:`projected_shape` is the exact output shape, and every
projection entry point takes ``target_dim=dim`` to land on that shape, so
independently projected layers come out identical in shape whatever their
source resolution.
"""


import numpy as np

from geo2stl.geo import M_PER_DEG_LAT, NSEW, m_per_deg_lon
from geo2stl.proj._base import EARTH_RADIUS, ProjectionType  # noqa: F401 (re-exports)
from geo2stl.proj.conic import (  # noqa: F401 (re-exports)
    _CONIC_AZIMUTHAL,
    _EXTENT_SAMPLES,
    _MAX_LAT,
    _MODEL_CACHE,
    _conic_azimuthal_model,
    _ConicAzimuthalModel,
    _project_conic_azimuthal,
    _tan_half,
    lcc_parameters,
    projected_fraction,
)
from geo2stl.proj.cylindrical import (  # noqa: F401 (re-exports)
    _X_SCALE,
    _gall_y,
    _miller_y,
    _project_cosine,
    _project_cylindrical_y,
    _project_equal_area,
    _project_equidistant,
    _project_lambert,
    _project_mercator,
    _project_sinusoidal,
)
from geo2stl.proj.grid import (  # noqa: F401 (re-exports)
    SHARED_SOURCE_MAX_FACTOR,
    SHARED_SOURCE_MAX_SIDE,
    _clip_nan_borders,
    _max_rect_hist,
    fit_grid,
    largest_valid_rect,
    projected_shape,
    shared_covers,
    shared_source_dim,
    shared_source_shape,
    source_dim,
    source_shape,
    verify_layer_alignment,
    wing_mask,
)
from geo2stl.proj.info import expected_aspect_ratio, get_projection_info  # noqa: F401
from geo2stl.proj.sampling import _sample_axis, _sample_grid, _take_lerp  # noqa: F401


def project_coordinates(
    mat: np.ndarray,
    bbox: NSEW,
    projection: ProjectionType = 'cosine',
    maintain_dimensions: bool = True,
    fill_value: float = np.nan,
    clip_nans: bool = False,
    order: int = 1,
    target_dim: int | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Project a geographic raster to a 2D planar coordinate system.

    Parameters
    ----------
    mat : np.ndarray
        Input 2D array (elevation/data values)
    bbox : tuple
        Bounding box as (north, south, east, west) in degrees
    projection : str
        Projection type: 'none', 'cosine', 'mercator', 'equidistant', 'lambert',
        'equal_area', 'sinusoidal', 'miller', 'gall', 'laea', 'lcc'
    maintain_dimensions : bool
        If True, output has same dimensions as input (uses interpolation).
        If False, dimensions may change based on projection.
    fill_value : float
        Value to use for areas outside the valid projection domain
    clip_nans : bool
        If True, strip leading/trailing columns and rows that are entirely NaN
        after projection (removes the padding added by cosine/mercator projections).
    order : int
        Interpolation order: 0 = nearest-neighbour (best for categorical /
        class-label data — preserves integer IDs), 1 = bilinear (default,
        best for continuous data like elevation).
    target_dim : int, optional
        Longest side of the output (user decision 2026-10-13: ``dim`` is the
        size after projection). The output is exactly
        :func:`projected_shape` ``(bbox, projection, target_dim,
        maintain_dimensions)`` whatever the input resolution, so layers
        sampled at different sizes land on one grid. Shape-preserving modes
        ('none', ``maintain_dimensions=True``) resample the input to that shape
        first. None keeps the legacy rule (output rows = input rows).

    Returns
    -------
    tuple
        (projected_array, metadata_dict)
        metadata contains projection info and scale factors
    """
    north, south, east, west = bbox
    out_shape = None
    if target_dim:
        out_shape = projected_shape(bbox, projection, target_dim, maintain_dimensions)
        if maintain_dimensions or projection == 'none':
            # The shape-preserving paths keep the input's shape: give them that shape.
            mat = fit_grid(mat, out_shape, categorical=(order == 0))
            out_shape = None
    m, n = mat.shape  # rows (lat), cols (lon)

    # Center latitude for reference
    center_lat = (north + south) / 2
    center_lon = (east + west) / 2

    metadata = {
        'projection': projection,
        'input_shape': (m, n),
        'bbox': bbox,
        'center_lat': center_lat,
        'center_lon': center_lon
    }

    if projection == 'none':
        # No transformation - just return a copy
        metadata['output_shape'] = (m, n)
        metadata['scale_x_m_per_px'] = (
            east - west) * m_per_deg_lon(center_lat) / n
        metadata['scale_y_m_per_px'] = (north - south) * M_PER_DEG_LAT / m
        return mat.copy(), metadata

    elif projection == 'cosine':
        result, metadata = _project_cosine(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection == 'mercator':
        result, metadata = _project_mercator(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection == 'equidistant':
        result, metadata = _project_equidistant(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection == 'lambert':
        result, metadata = _project_lambert(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection == 'equal_area':
        result, metadata = _project_equal_area(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection == 'sinusoidal':
        result, metadata = _project_sinusoidal(
            mat, bbox, maintain_dimensions, fill_value, metadata, order=order,
            out_shape=out_shape)

    elif projection in _CONIC_AZIMUTHAL:
        result, metadata = _project_conic_azimuthal(
            mat, bbox, projection, maintain_dimensions, fill_value, metadata,
            order=order, out_shape=out_shape)

    elif projection == 'miller':
        result, metadata = _project_cylindrical_y(
            mat, bbox, maintain_dimensions, fill_value, metadata,
            _miller_y, order=order, out_shape=out_shape)

    elif projection == 'gall':
        result, metadata = _project_cylindrical_y(
            mat, bbox, maintain_dimensions, fill_value, metadata,
            _gall_y, order=order, x_scale=_X_SCALE['gall'], out_shape=out_shape)

    else:
        raise ValueError(f"Unknown projection: {projection}")

    # clip_nans trims all-NaN border rows/cols — but that inherently changes
    # the shape, which would silently violate maintain_dimensions=True's
    # documented contract ("output has same dimensions as input", full stop).
    # A lat-warping projection (mercator/lambert/equidistant/sinusoidal/
    # miller/gall) can introduce genuine edge NaNs even when out_m==m, so
    # without this guard maintain_dimensions=True + clip_nans=True could
    # silently return a shape 1+ px smaller than the input (found via
    # F-PROJ-DIMS cross-projection Playwright verification: mercator
    # returned (128,200) instead of the input's (129,200) with both flags
    # on). maintain_dimensions=True wins — clip_nans is skipped in that mode.
    if clip_nans and not maintain_dimensions and result.ndim == 2 and out_shape is None:
        # Strip columns where every value is NaN
        col_has_data = ~np.all(np.isnan(result), axis=0)
        if col_has_data.any():
            result = result[:, col_has_data]
        # Strip rows where every value is NaN
        row_has_data = ~np.all(np.isnan(result), axis=1)
        if row_has_data.any():
            result = result[row_has_data, :]
        metadata['output_shape'] = result.shape

    return result, metadata


# Convenience function matching original API
def proj_map_geo_to_2D(
    mat: np.ndarray,
    NSEW: np.ndarray,
    clip_out: bool = True,
    projection: ProjectionType = 'cosine',
    maintain_dimensions: bool = False
) -> np.ndarray:
    """
    Backward-compatible wrapper for the original proj_map_geo_to_2D function.

    Parameters
    ----------
    mat : np.ndarray
        Input elevation matrix
    NSEW : np.ndarray
        Bounding box as [north, south, east, west]
    clip_out : bool
        If True and maintain_dimensions=False, clip NaN columns (original behavior)
    projection : str
        Projection type (default: 'cosine' for backward compatibility)
    maintain_dimensions : bool
        If True, output has same dimensions as input

    Returns
    -------
    np.ndarray
        Projected matrix
    """
    bbox = tuple(NSEW)
    result, metadata = project_coordinates(
        mat, bbox,
        projection=projection,
        maintain_dimensions=maintain_dimensions,
        fill_value=np.nan
    )
    return result


def project_grid(arr: np.ndarray,
                 north: float, south: float, east: float, west: float,
                 projection: ProjectionType,
                 clip_nans: bool,
                 categorical: bool = False,
                 maintain_dimensions: bool = False,
                 target_dim: int | None = None) -> np.ndarray:
    """Apply a geo2stl projection to a 2-D array.

    Convenience wrapper used by DEM/hydrology pipelines that need a single
    projected output array without the metadata dict.

    Parameters
    ----------
    arr :         2-D input raster (elevation, water mask, etc.)
    north/south/east/west : geographic bounds in degrees
    projection :  projection type string ('cosine', 'mercator', etc.)
    clip_nans :   if True, strip all-NaN edge rows/columns after projecting
    categorical : if True, use nearest-neighbour interpolation (order=0) to
                  preserve integer class IDs; NaN fill is replaced with 0.
    maintain_dimensions : if True, output keeps the input's pixel shape
                  (legacy/opt-in). Default False — output reflects the
                  projection's true geographic aspect ratio (F-PROJ-DIMS).
    target_dim :  longest side of the output; the output is then exactly
                  :func:`projected_shape` whatever ``arr``'s size (see
                  :func:`project_coordinates`). Pass the request's ``dim``.
    """
    projected, _meta = project_coordinates(
        arr, (north, south, east, west),
        projection=projection,
        maintain_dimensions=maintain_dimensions,
        fill_value=np.nan,
        clip_nans=clip_nans,
        order=0 if categorical else 1,
        target_dim=target_dim,
    )
    if categorical:
        projected = np.nan_to_num(projected, nan=0.0)
    return projected


def project_water_arrays(water_mask: np.ndarray,
                         esa_img: np.ndarray,
                         north: float, south: float, east: float, west: float,
                         projection: ProjectionType,
                         clip_nans: bool,
                         align_streams: bool = True,
                         maintain_dimensions: bool = False,
                         target_dim: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Project water and ESA arrays via common projection helpers.

    Each stream is projected independently through ``project_coordinates``.
    If ``align_streams=True`` (default), a shared valid-data mask is used when
    clipping NaN borders so both arrays keep identical output shapes. This
    requires water_mask and esa_img to already share the same input shape
    (true at every call site — both come from one fetch_water_mask() call).
    With ``target_dim`` both land on :func:`projected_shape` and no border is
    clipped (see :func:`project_coordinates`).

    The mask stays bilinear (order 1) then ``> 0.5``: nearest-neighbour (order 0)
    is not the same threshold. On a synthetic lakes-and-rivers mask at dim 2000 it
    flipped ~1 % of all pixels (~5 % of water pixels, mostly 1-3 px river edges) to
    save 15-30 ms (F-SPEED #14, measured 2026-10-14).
    """
    wm_proj, _wm_meta = project_coordinates(
        water_mask, (north, south, east, west),
        projection=projection,
        maintain_dimensions=maintain_dimensions,
        fill_value=np.nan,
        clip_nans=False,
        target_dim=target_dim,
    )
    esa_proj, _esa_meta = project_coordinates(
        esa_img.astype(np.float32), (north, south, east, west),
        projection=projection,
        maintain_dimensions=maintain_dimensions,
        fill_value=0,
        clip_nans=False,
        order=0,
        target_dim=target_dim,
    )

    if clip_nans and wm_proj.ndim == 2 and not target_dim:
        wm_nan = np.isnan(wm_proj)
        esa_nan = np.isnan(esa_proj)
        if align_streams:
            shared_nan = wm_nan | esa_nan
            wm_proj = _clip_nan_borders(wm_proj, shared_nan)
            esa_proj = _clip_nan_borders(esa_proj, shared_nan)
        else:
            wm_proj = _clip_nan_borders(wm_proj, wm_nan)
            esa_proj = _clip_nan_borders(esa_proj, esa_nan)

    wm_proj = (wm_proj > 0.5).astype(np.float32)
    esa_proj = np.nan_to_num(esa_proj, nan=0.0)
    return wm_proj, esa_proj


def project_rgb_image(img_arr: np.ndarray,
                      north: float, south: float, east: float, west: float,
                      projection: ProjectionType,
                      clip_nans: bool,
                      maintain_dimensions: bool = False,
                      target_dim: int | None = None) -> np.ndarray:
    """Project an RGB image channel-by-channel and return uint8 output
    (``target_dim``: see :func:`project_coordinates`)."""
    channels = []
    nan_mask = None
    for c in range(img_arr.shape[2]):
        ch = img_arr[:, :, c].astype(np.float32)
        projected, _meta = project_coordinates(
            ch, (north, south, east, west),
            projection=projection,
            maintain_dimensions=maintain_dimensions,
            fill_value=np.nan,
            clip_nans=False,
            target_dim=target_dim,
        )
        if nan_mask is None:
            nan_mask = np.isnan(projected)
        projected = np.nan_to_num(projected, nan=0.0)
        channels.append(projected)

    result = np.stack(channels, axis=-1)

    if clip_nans and not target_dim and nan_mask is not None and nan_mask.ndim == 2:
        result = _clip_nan_borders(result, nan_mask)

    return np.clip(result, 0, 255).astype(np.uint8)
