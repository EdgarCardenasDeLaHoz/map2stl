"""Cosine, equidistant, mercator, lambert, sinusoidal, miller and gall projections.

Split out of geo2stl/projections.py. ``_project_cosine`` lives here (not in the entry) because
``_project_equidistant`` and the conic fallback call it, and the entry imports this module.
"""

import cv2
import numpy as np

from geo2stl.geo import M_PER_DEG_LAT, M_PER_DEG_LON_EQ, NSEW
from geo2stl.proj import sampling
from geo2stl.proj._base import EARTH_RADIUS


def _project_cosine(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Original cosine latitude correction.
    Squishes horizontal pixels by cos(lat) to approximate local scale.
    """
    north, south, east, west = bbox
    m, n = mat.shape

    # Create coordinate grids
    lat_values = np.linspace(north, south, m)
    cos_lat = np.cos(np.radians(lat_values))

    # Average cosine factor
    avg_cos = np.mean(cos_lat)
    metadata['cos_factor'] = float(avg_cos)

    if maintain_dimensions:
        # Resample to maintain dimensions
        # Each row needs different horizontal scaling
        result = np.full((m, n), fill_value, dtype=np.float64)

        for i, c in enumerate(cos_lat):
            row = mat[i, :]
            # Scale factor relative to center
            scale = c / avg_cos

            if scale < 0.01:  # Near poles
                continue

            # Number of valid pixels in this row
            new_width = int(n * scale)
            if new_width < 1:
                continue

            # Resample the row
            x_old = np.linspace(0, 1, n)
            x_new = np.linspace(0, 1, new_width)
            if order == 0:
                # Nearest-neighbour: pick closest source pixel
                indices = np.clip(
                    np.round(x_new * (n - 1)).astype(int), 0, n - 1)
                row_resampled = row[indices]
            else:
                row_resampled = np.interp(x_new, x_old, row)

            # Center the resampled row
            start = (n - new_width) // 2
            end = start + new_width
            if start >= 0 and end <= n:
                result[i, start:end] = row_resampled
            else:
                # Handle edge cases
                src_start = max(0, -start)
                src_end = min(new_width, n - start)
                dst_start = max(0, start)
                dst_end = min(n, end)
                if src_end > src_start and dst_end > dst_start:
                    result[i, dst_start:dst_end] = row_resampled[src_start:src_end]

        metadata['output_shape'] = (m, n)
        # Scale in meters per pixel (approximate at center)
        metadata['scale_x_m_per_px'] = (east - west) * M_PER_DEG_LON_EQ * avg_cos / n
        metadata['scale_y_m_per_px'] = (north - south) * M_PER_DEG_LAT / m

        return result, metadata

    else:
        # True-aspect-ratio output: cosine correction narrows the row width
        # by avg_cos relative to the input, so the output is proportionally
        # narrower — deterministic from (m, n, bbox) alone, matching the
        # pattern used by _project_mercator/_project_lambert/_project_equidistant
        # so independently-projected layers from the same bbox/dim/projection
        # land on identical output shapes (the cross-layer alignment guarantee).
        out_m = m
        out_n = max(1, int(round(n * avg_cos)))
        if out_shape:
            out_m, out_n = out_shape
        interp = cv2.INTER_NEAREST if order == 0 else cv2.INTER_LINEAR
        result = cv2.resize(mat.astype(np.float32), (out_n, out_m),
                            interpolation=interp)

        metadata['output_shape'] = (out_m, out_n)
        metadata['scale_x_m_per_px'] = (east - west) * M_PER_DEG_LON_EQ * avg_cos / out_n
        metadata['scale_y_m_per_px'] = (north - south) * M_PER_DEG_LAT / out_m

        return result.astype(np.float64), metadata


# ---------------------------------------------------------------------------
# Generic cylindrical projection
# ---------------------------------------------------------------------------
# A cylindrical projection maps longitude linearly to x and latitude to y via a
# monotonic function y = f(lat) (degrees in, unitless out). Any such projection
# (Mercator, Lambert, Miller, Gall, ...) is a one-liner given f. We inverse-sample
# on a regular y grid so maintain_dimensions holds and the result stays aligned
# with all other layers. Sampling goes through _sample_grid.

def _miller_y(lat_deg):
    """Miller Cylindrical: y = 1.25 * ln(tan(pi/4 + 0.4*phi)). Compromise."""
    phi = np.radians(np.clip(lat_deg, -89.9, 89.9))
    return 1.25 * np.log(np.tan(np.pi / 4 + 0.4 * phi))


# x = scale * lambda for the cylindrical projections sharing _project_cylindrical_y.
# Gall stereographic is x = lambda / sqrt(2) (projecting onto a cylinder secant at 45°);
# until 2026-10-02 it used Miller's x = lambda and came out sqrt(2) too wide.
_X_SCALE = {'miller': 1.0, 'gall': 1.0 / np.sqrt(2)}


def _gall_y(lat_deg):
    """Gall Stereographic: y = (1 + sqrt(2)/2) * tan(phi/2). Compromise."""
    phi = np.radians(np.clip(lat_deg, -89.9, 89.9))
    return (1 + np.sqrt(2) / 2) * np.tan(phi / 2)


def _project_cylindrical_y(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    y_of_lat,
    order: int = 1,
    x_scale: float = 1.0,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """Project a raster with a cylindrical y = y_of_lat(lat), x = x_scale * lon transform.

    Longitude is linear in x; latitude is warped in y by ``y_of_lat`` (a
    numpy-vectorized function taking degrees). Output keeps the input shape
    when maintain_dimensions is True; otherwise output width is derived from
    the true aspect ratio in projected space (deterministic from (m, n,
    bbox), matching _project_mercator/_project_lambert so independently
    projected layers from the same bbox/dim/projection stay aligned).
    """
    north, south, east, west = bbox
    m, n = mat.shape

    # y range in projected space, sampled uniformly for the output rows.
    y_north = float(y_of_lat(np.array([north]))[0])
    y_south = float(y_of_lat(np.array([south]))[0])

    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        proj_height = abs(y_north - y_south)
        proj_width = np.radians(east - west) * x_scale
        aspect = proj_width / proj_height if proj_height else 1.0
        out_m = m
        out_n = max(1, int(round(m * aspect)))
        if out_shape:
            out_m, out_n = out_shape

    y_out = np.linspace(y_north, y_south, out_m)

    # Invert numerically: for each output y, find the latitude that maps to it.
    # A dense monotonic lookup over the bbox latitude span is exact enough and
    # avoids per-projection closed-form inverses.
    lat_dense = np.linspace(north, south, 4096)
    y_dense = y_of_lat(lat_dense)
    # y_dense is monotonic decreasing (north->south); np.interp needs ascending x.
    lat_sample = np.interp(y_out, y_dense[::-1], lat_dense[::-1])

    lon_sample = np.linspace(west, east, out_n)

    lat_px = np.clip((north - lat_sample) / (north - south) * (m - 1), 0, m - 1)
    lon_px = np.clip((lon_sample - west) / (east - west) * (n - 1), 0, n - 1)
    result = sampling._sample_grid(mat, lat_px, lon_px, order, fill_value)

    metadata['output_shape'] = (out_m, out_n)
    metadata['y_range'] = (y_north, y_south)
    return result, metadata


def _project_equal_area(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """Cylindrical equal-area with the standard parallel at the bbox centre latitude.

    ``x = lon * cos(phi_s)``, ``y = sin(lat) / cos(phi_s)``. Area is exact everywhere; scale
    is true along ``phi_s`` rather than along the equator (``lambert``), so a mid-latitude box
    keeps its shape better. At ``phi_s = 0`` this is ``lambert``.
    """
    north, south, _east, _west = bbox
    cos_s = float(np.cos(np.radians((north + south) / 2)))
    metadata['standard_parallel'] = (north + south) / 2

    def y_of_lat(lat_deg):
        return np.sin(np.radians(lat_deg)) / cos_s

    return _project_cylindrical_y(
        mat, bbox, maintain_dimensions, fill_value, metadata, y_of_lat,
        order=order, x_scale=cos_s, out_shape=out_shape)


def _project_mercator(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Web Mercator projection.
    Conformal (preserves angles), but distorts area at high latitudes.
    """
    north, south, east, west = bbox
    m, n = mat.shape

    # Clamp latitudes to avoid infinity at poles
    max_lat = 85.0
    north_clamped = min(north, max_lat)
    south_clamped = max(south, -max_lat)

    def lat_to_mercator_y(lat):
        """Convert latitude to Mercator Y coordinate."""
        lat_rad = np.radians(np.clip(lat, -max_lat, max_lat))
        return np.log(np.tan(np.pi/4 + lat_rad/2))

    def mercator_y_to_lat(y):
        """Convert Mercator Y back to latitude."""
        return np.degrees(2 * np.arctan(np.exp(y)) - np.pi/2)

    # Mercator Y range
    y_north = lat_to_mercator_y(north_clamped)
    y_south = lat_to_mercator_y(south_clamped)

    # Create output grid
    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        # Aspect ratio in Mercator space
        merc_height = abs(y_north - y_south)
        merc_width = np.radians(east - west)
        aspect = merc_width / merc_height
        out_m = m
        out_n = int(m * aspect)
        if out_shape:
            out_m, out_n = out_shape

    # Output coordinates in Mercator space
    y_out = np.linspace(y_north, y_south, out_m)
    x_out = np.linspace(np.radians(west), np.radians(east), out_n)

    # Convert Mercator coordinates back to lat/lon for sampling
    lat_sample = mercator_y_to_lat(y_out)
    lon_sample = np.degrees(x_out)

    # Create sampling grid
    # Map to input pixel coordinates
    lat_px = np.clip((north - lat_sample) / (north - south) * (m - 1), 0, m - 1)
    lon_px = np.clip((lon_sample - west) / (east - west) * (n - 1), 0, n - 1)
    result = sampling._sample_grid(mat, lat_px, lon_px, order, fill_value)

    metadata['output_shape'] = (out_m, out_n)
    metadata['mercator_y_range'] = (y_north, y_south)

    # Scale at the equator
    metadata['scale_m_per_px'] = EARTH_RADIUS * np.radians(east - west) / out_n

    return result, metadata


def _project_equidistant(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Equidistant Cylindrical projection.
    Preserves distances along meridians.
    """
    north, south, east, west = bbox
    m, n = mat.shape

    # Standard parallel (where scale is true)
    center_lat = (north + south) / 2
    cos_std = np.cos(np.radians(center_lat))

    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        # True aspect ratio
        lat_range = north - south
        lon_range = (east - west) * cos_std
        aspect = lon_range / lat_range
        out_m = m
        out_n = max(1, int(m * aspect))
        if out_shape:
            out_m, out_n = out_shape

    # For equidistant, we just need to adjust horizontal scale
    # This is essentially the same as cosine correction with maintain_dimensions
    if maintain_dimensions:
        return _project_cosine(mat, bbox, True, fill_value, metadata, order=order)

    # Resample to correct aspect ratio
    interp = cv2.INTER_NEAREST if order == 0 else cv2.INTER_LINEAR
    result = cv2.resize(mat.astype(np.float32), (out_n, out_m),
                        interpolation=interp)

    metadata['output_shape'] = (out_m, out_n)
    metadata['standard_parallel'] = center_lat
    metadata['scale_x_m_per_px'] = (east - west) * M_PER_DEG_LON_EQ * cos_std / out_n
    metadata['scale_y_m_per_px'] = (north - south) * M_PER_DEG_LAT / out_m

    return result, metadata


def _project_lambert(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Lambert Cylindrical Equal-Area projection.
    Preserves area, but distorts shapes.
    """
    north, south, east, west = bbox
    m, n = mat.shape

    def lat_to_lambert_y(lat):
        """Convert latitude to Lambert Y coordinate."""
        return np.sin(np.radians(lat))

    def lambert_y_to_lat(y):
        """Convert Lambert Y back to latitude."""
        return np.degrees(np.arcsin(np.clip(y, -1, 1)))

    # Lambert Y range
    y_north = lat_to_lambert_y(north)
    y_south = lat_to_lambert_y(south)

    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        # Equal area aspect ratio
        lambert_height = abs(y_north - y_south)
        lambert_width = np.radians(east - west)
        aspect = lambert_width / lambert_height
        out_m = m
        out_n = max(1, int(m * aspect))
        if out_shape:
            out_m, out_n = out_shape

    # Output coordinates
    y_out = np.linspace(y_north, y_south, out_m)

    # Convert back to latitude for sampling
    lat_sample = lambert_y_to_lat(y_out)

    # Longitude is linear
    lon_sample = np.linspace(west, east, out_n)

    # Map to input pixel coordinates
    lat_px = np.clip((north - lat_sample) / (north - south) * (m - 1), 0, m - 1)
    lon_px = np.clip((lon_sample - west) / (east - west) * (n - 1), 0, n - 1)
    result = sampling._sample_grid(mat, lat_px, lon_px, order, fill_value)

    metadata['output_shape'] = (out_m, out_n)
    metadata['lambert_y_range'] = (y_north, y_south)

    return result, metadata


def _project_sinusoidal(
    mat: np.ndarray,
    bbox: NSEW,
    maintain_dimensions: bool,
    fill_value: float,
    metadata: dict,
    order: int = 1,
    out_shape: tuple[int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Sinusoidal (Sanson-Flamsteed) projection.
    Equal-area pseudocylindrical projection.
    """
    north, south, east, west = bbox
    m, n = mat.shape

    center_lon = (east + west) / 2

    if maintain_dimensions:
        out_m, out_n = m, n
    else:
        # True aspect ratio: sinusoidal's projected width at a given latitude
        # is (east-west)*cos(lat) — widest at whichever bbox edge is closest
        # to the equator. Sizing out_n from that widest row (rather than a
        # fixed out_n = n) means no valid data is clipped by undersizing, and
        # the empty "wing" corners are trimmed by the existing clip_nans path
        # exactly as they are today. Deterministic from (m, n, bbox), so
        # independently projected layers from the same bbox/dim stay aligned.
        widest_cos = max(abs(np.cos(np.radians(north))), abs(np.cos(np.radians(south))))
        lat_height = np.radians(north - south) or 1.0
        proj_width = np.radians(east - west) * widest_cos
        aspect = proj_width / lat_height
        out_m = m
        out_n = max(1, int(round(m * aspect)))
        if out_shape:
            out_m, out_n = out_shape

    # Vectorized inverse sample. For each output row i (latitude lat) and each
    # output column (normalized x in [-1, 1]):
    #     lon = x * half_width / cos(lat) + center_lon
    # We build the full (out_m, out_n) lon-sample grid at once and sample it in
    # one _sample_grid call (the row coordinate is per row, the column per cell).
    lat_values = np.linspace(north, south, out_m)
    x_out = np.linspace(-1.0, 1.0, out_n)          # (out_n,)
    half_width = (east - west) / 2.0

    # x in [-1, 1] spans the widest row, (east-west)/2 * widest_cos either side of the
    # centre; a row at latitude lat covers lon = centre + x * half_width * widest_cos / cos(lat).
    # Until 2026-10-02 the widest_cos factor was missing, so only the middle cos(lat) of the
    # width held data and the rest was trimmed: a 37° N box came out 20 % too narrow.
    widest_cos = max(abs(np.cos(np.radians(north))), abs(np.cos(np.radians(south))))
    cos_lat = np.cos(np.radians(lat_values))       # (out_m,)
    # Guard the poles: rows with ~0 cosine can't be sampled (division blows up).
    safe = cos_lat >= 0.01
    cos_lat_safe = np.where(safe, cos_lat, 1.0)

    # lon_sample[i, j] = x_out[j] * half_width * widest_cos / cos_lat[i] + center_lon
    lon_sample = (x_out[None, :] * half_width * widest_cos) / cos_lat_safe[:, None] + center_lon

    eps = 1e-9 * abs(east - west)
    valid = (lon_sample >= west - eps) & (lon_sample <= east + eps) & safe[:, None]

    # Input pixel coordinates for every output cell.
    lon_px = np.clip((lon_sample - west) / (east - west) * (n - 1), 0, n - 1)
    lat_px = (north - lat_values) / (north - south) * (m - 1)
    result = sampling._sample_grid(mat, lat_px, lon_px, order, fill_value)   # fresh float64
    result[~valid] = fill_value

    metadata['output_shape'] = (out_m, out_n)
    metadata['center_lon'] = center_lon

    return result, metadata
