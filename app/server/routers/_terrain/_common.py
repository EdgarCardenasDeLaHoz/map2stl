"""Shared router object and sync helpers. Part of ``app.server.routers.terrain`` (split by endpoint group); the names are re-exported there."""

import logging

import numpy as np
from fastapi import APIRouter

from app.api_models.errors import Problem
from geo2stl.geo import NSEW
from geo2stl.projections import (
    ProjectionType,
    shared_covers,
    shared_source_dim,
    shared_source_shape,
)
from geo2stl.projections import (
    source_dim as _source_dim,
)
from geo2stl.projections import (
    source_shape as _source_shape,
)

logger = logging.getLogger("app.server.routers.terrain")
router = APIRouter(tags=["terrain"])

#: Body of an error status the terrain routes return.
_ERR = {"model": Problem}


# ---------------------------------------------------------------------------
# Sync compute helpers (called via run_in_executor to avoid blocking the loop)
# ---------------------------------------------------------------------------


def _layer_source_dim(dim: int, bbox: NSEW,
                      projection: ProjectionType, maintain_dimensions: bool) -> int:
    """Sampling size for a layer that is fetched once per box (water, ESA).

    The shared source grid (``geo2stl.projections.shared_source_dim``) is fine
    enough for every projection, so a projection switch reuses the cached fetch
    instead of downloading from Earth Engine again (7-12 s on a large box). A
    projection the shared grid cannot cover keeps its own ``source_dim``.
    """

    own = _source_dim(dim, bbox, projection, maintain_dimensions)
    if maintain_dimensions:
        return own
    if shared_covers(shared_source_shape(dim, bbox, maintain_dimensions),
                     _source_shape(dim, bbox, projection, maintain_dimensions)):
        return max(own, shared_source_dim(dim, bbox, maintain_dimensions))
    return own


def _dem_empty_warning(im: np.ndarray) -> str | None:
    """Return a user-facing warning if the DEM has no usable elevation data.

    A flat (all-equal, incl. all-zero) or all-NaN array means the source had
    no coverage for this bbox — the local fallback returns zeros in that case.
    Returns None when the DEM contains real relief.
    """
    if im is None or im.size == 0:
        return "The DEM for this region is empty."
    finite = im[np.isfinite(im)]
    if finite.size == 0 or float(np.ptp(finite)) == 0.0:
        return (
            "No elevation data covers this region (the DEM is flat). Try a "
            "smaller area, or switch the DEM source to an OpenTopography "
            "dataset — that needs a free API key, which you can add in the "
            "\U0001f511 Keys panel."
        )
    return None

