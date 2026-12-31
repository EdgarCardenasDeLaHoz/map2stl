"""
geo2stl/dem_payload.py - DEM response payload, raw DEM array and the bbox -> STL pipeline.

Split out of geo2stl/dem.py (F-SPLITFILES 13); ``geo2stl.dem`` re-exports every name.
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

import cv2 as _cv2
import numpy as np
from numpy2stl import array_to_mesh, triangles_to_facets, writeSTL

from geo2stl.processing import upsample_dem
from geo2stl.projections import project_grid
from geo2stl.tiles import stitch_tiles_no_rasterio

logger = logging.getLogger(__name__)


def make_dem_payload(im: np.ndarray, west, south, east, north,
                     show_sat: bool, upscale_dim: int | None = None) -> dict:
    """
    Build the standard DEM response dict from a numpy array.

    Elevation values are encoded as base64 little-endian float32 to avoid
    the cost of converting large arrays to Python lists and JSON-serialising
    them on the main event-loop thread.  The client decodes with:
        new Float32Array(await res.arrayBuffer())  (after atob + Uint8Array)

    Optionally upsamples to upscale_dim before serialising (used for cache hits).
    """
    if upscale_dim:
        im = upsample_dem(im, upscale_dim)
    # Preserve NaN padding in the binary payload so projected invalid regions
    # remain distinguishable on the client (transparent in renderer) and the
    # clip-valid toggle has a visible effect. Only clamp infinities.
    im_clean = im.astype(np.float32, copy=True)
    im_clean[np.isposinf(im_clean)] = np.finfo(np.float32).max
    im_clean[np.isneginf(im_clean)] = np.finfo(np.float32).min
    h_px, w_px = im_clean.shape
    return {
        "dem_values_b64": base64.b64encode(im_clean.ravel().tobytes()).decode("ascii"),
        "dimensions":     [h_px, w_px],
        "min_elevation":  float(np.nanmin(im)),
        "max_elevation":  float(np.nanmax(im)),
        "mean_elevation": float(np.nanmean(im)),
        "bbox":           [west, south, east, north],
        "show_sat":       show_sat,
        "sat_available":  False,
    }


def compute_raw_dem(north, south, east, west, dim, depth_scale):
    """Compute raw (unprocessed) DEM array. Call via run_in_executor."""
    target_bbox = np.array((north, south, east, west))
    im = stitch_tiles_no_rasterio(target_bbox) * 1.0
    im[im < 0] = im[im < 0] * depth_scale
    im = project_grid(im, north, south, east, west,
                      projection='cosine', clip_nans=True)
    h, w = im.shape
    if h > w:
        new_h, new_w = dim, max(1, int(dim * w / h))
    else:
        new_w, new_h = dim, max(1, int(dim * h / w))
    im_r = _cv2.resize(im, (new_w, new_h), interpolation=_cv2.INTER_LINEAR)
    return im_r


# ---------------------------------------------------------------------------
# Mesh generation — bbox → DEM → STL pipeline
# ---------------------------------------------------------------------------

def create_dem_model(im: np.ndarray, **kwargs) -> list:
    """Convert a DEM array to a list of mesh dicts via numpy2stl.

    Returns a list of dicts with keys ``vertices``, ``faces``, ``name``.
    Extra *kwargs* are forwarded to :func:`numpy2stl.array_to_mesh`.
    """

    # array_to_mesh accepts kwargs like mask_val, solid, walls, floor, floor_val
    mesh_kwargs = {k: v for k, v in kwargs.items()
                   if k in ("mask_val", "solid", "floor_val", "walls", "floor")}
    vertices, faces = array_to_mesh(im, **mesh_kwargs)
    return [{"vertices": vertices, "faces": faces, "name": "terrain"}]


def process_region(
    name: str,
    bbox: tuple,
    output_dir,
    **processing_kwargs,
) -> str:
    """End-to-end bbox → STL pipeline: fetch DEM, build mesh, write STL file.

    Args:
        name: Region name used as the output filename stem.
        bbox: ``(north, south, east, west)`` bounding box.
        output_dir: Directory where the STL is written (created if absent).
        **processing_kwargs: Forwarded to :func:`make_dem_image` and
            :func:`create_dem_model`.

    Returns:
        Absolute path of the written STL file.
    """

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    from geo2stl.dem import (  # lazy: cycle geo2stl.dem_payload|geo2stl.dem
        make_dem_image,  # dem imports this module
    )

    im = make_dem_image(bbox, **processing_kwargs)
    models = create_dem_model(im, **processing_kwargs)

    stl_path = output_dir / f"{name}.stl"
    vertices = models[0]["vertices"]
    faces = models[0]["faces"]
    facets = triangles_to_facets(vertices[faces])
    writeSTL(facets, str(stl_path))
    logger.info("Saved terrain STL: %s", stl_path)
    return str(stl_path)
