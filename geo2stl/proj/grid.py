"""Grid helpers: NaN-border clipping, largest valid rectangle, projected / source shapes,
shared-grid sizing, fit_grid and layer-alignment checks.

Split out of geo2stl/projections.py.
"""

import cv2
import numpy as np
from scipy import ndimage

from geo2stl.proj._base import ProjectionType
from geo2stl.proj.info import expected_aspect_ratio, get_projection_info


def _clip_nan_borders(arr: np.ndarray, nan_mask: np.ndarray) -> np.ndarray:
    """Clip border rows/cols where all values are NaN according to *nan_mask*."""
    if arr.ndim == 2:
        col_has_data = ~np.all(nan_mask, axis=0)
        if col_has_data.any():
            arr = arr[:, col_has_data]
            nan_mask = nan_mask[:, col_has_data]
        row_has_data = ~np.all(nan_mask, axis=1)
        if row_has_data.any():
            arr = arr[row_has_data, :]
        return arr

    if arr.ndim == 3:
        col_has_data = ~np.all(nan_mask, axis=0)
        if col_has_data.any():
            arr = arr[:, col_has_data, :]
            nan_mask = nan_mask[:, col_has_data]
        row_has_data = ~np.all(nan_mask, axis=1)
        if row_has_data.any():
            arr = arr[row_has_data, :, :]
        return arr

    return arr


def wing_mask(grid: np.ndarray) -> np.ndarray:
    """Non-finite cells in connected regions that touch the grid border (the "wings").

    sinusoidal / laea / lcc return a full rectangle whose cells outside the bbox are
    NaN, curved and joined to the border. A NaN void wholly inside the grid (a real
    DEM hole) is not a wing. Connectivity is 4-neighbour.
    """
    bad = ~np.isfinite(np.asarray(grid))
    if not bad.any():
        return bad
    labels, n = ndimage.label(bad)
    edge = np.unique(np.concatenate(
        [labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    edge = edge[edge > 0]
    if edge.size == 0:
        return np.zeros_like(bad)
    return np.isin(labels, edge)


def _max_rect_hist(free: np.ndarray) -> tuple[int, int, int, int]:
    """Largest all-True rectangle ``(r0, r1, c0, c1)`` (half-open), histogram + stack, O(H*W)."""
    h, w = free.shape
    heights = [0] * w
    best, area = (0, 0, 0, 0), 0
    for r in range(h):
        row = free[r].tolist()
        heights = [hh + 1 if ok else 0 for hh, ok in zip(heights, row, strict=True)]
        stack: list[int] = []
        for c in range(w + 1):
            cur = heights[c] if c < w else 0
            while stack and heights[stack[-1]] >= cur:
                top = stack.pop()
                left = stack[-1] + 1 if stack else 0
                a = heights[top] * (c - left)
                if a > area:
                    area, best = a, (r + 1 - heights[top], r + 1, left, c)
            stack.append(c)
    return best


def largest_valid_rect(grid: np.ndarray, max_cells: int = 512) -> tuple[int, int, int, int]:
    """Largest axis-aligned rectangle ``(r0, r1, c0, c1)`` (half-open) free of wing cells.

    Wing cells are :func:`wing_mask`; a grid without any returns the full extent, so
    projections that fill their rectangle are unchanged. The search runs on a grid
    coarsened to at most ``max_cells`` per side (a block is a wing if any cell is), then
    the rectangle grows back one row/column at a time while the new line holds no wing
    cell, so the result is wing-free at full resolution and costs O(max_cells^2).
    """
    h, w = grid.shape[:2]
    wing = wing_mask(grid[..., 0] if grid.ndim == 3 else grid)
    if not wing.any():
        return 0, h, 0, w
    k = max(1, -(-max(h, w) // max_cells))
    if k > 1:
        ph, pw = -(-h // k) * k, -(-w // k) * k
        padded = np.ones((ph, pw), dtype=bool)   # padding counts as wing: stays outside
        padded[:h, :w] = wing
        coarse = padded.reshape(ph // k, k, pw // k, k).any(axis=(1, 3))
    else:
        coarse = wing
    r0, r1, c0, c1 = _max_rect_hist(~coarse)
    r0, r1, c0, c1 = r0 * k, min(r1 * k, h), c0 * k, min(c1 * k, w)
    if r1 <= r0 or c1 <= c0:
        return 0, h, 0, w    # all wing: leave the grid to the caller's own fallback
    if k > 1:
        grew = True
        while grew:
            grew = False
            if r0 > 0 and not wing[r0 - 1, c0:c1].any():
                r0 -= 1
                grew = True
            if r1 < h and not wing[r1, c0:c1].any():
                r1 += 1
                grew = True
            if c0 > 0 and not wing[r0:r1, c0 - 1].any():
                c0 -= 1
                grew = True
            if c1 < w and not wing[r0:r1, c1].any():
                c1 += 1
                grew = True
    return r0, r1, c0, c1


def projected_shape(bbox: tuple[float, float, float, float],
                    projection: ProjectionType,
                    dim: int,
                    maintain_dimensions: bool = False) -> tuple[int, int]:
    """Return the ``(rows, cols)`` of a projected grid whose longest side is *dim*.

    The aspect ratio is the projection's true one for this bbox
    (:func:`expected_aspect_ratio` for an equal-angle input), or the bbox's
    plate-carree ratio for ``'none'`` and for ``maintain_dimensions=True``
    (which keeps the input's shape). ``project_coordinates(..., target_dim=dim)``
    produces exactly this shape, so every layer projected with the same
    ``(bbox, projection, dim, maintain_dimensions)`` matches pixel for pixel.
    """
    dim = max(1, int(dim))
    aspect = float(expected_aspect_ratio(bbox, 'none' if maintain_dimensions else projection))
    if not np.isfinite(aspect) or aspect <= 0:
        aspect = 1.0
    if aspect >= 1.0:
        return max(1, int(round(dim / aspect))), dim
    return dim, max(1, int(round(dim * aspect)))


def source_dim(dim: int,
               bbox: tuple[float, float, float, float],
               projection: ProjectionType,
               maintain_dimensions: bool = False) -> int:
    """Longest side of the plate-carree (equal-angle) grid to sample for a
    requested projected size *dim*.

    The single source of truth for "how large to fetch or rasterise before
    projecting" (user decision 2026-10-13: ``dim`` is the longest side *after*
    projection). The source grid is at least as large as
    :func:`projected_shape` on both axes, so the projection only ever
    downsamples: source rows ``s >= out_rows`` and cols ``s * R >= out_cols``
    (``R`` = lon span / lat span). ``'none'`` and ``maintain_dimensions=True``
    keep the shape, so the answer is *dim*. San Francisco (37.66-37.82 N,
    cosine, dim 600): 758, which projects to 600 x 541.
    """
    dim = max(1, int(dim))
    if maintain_dimensions or projection == 'none':
        return dim
    raw = float(expected_aspect_ratio(bbox, 'none'))
    if not np.isfinite(raw) or raw <= 0:
        return dim
    rows, cols = projected_shape(bbox, projection, dim)
    s = max(rows, cols / raw)                      # source rows
    return max(1, int(np.ceil(max(s, s * raw) - 1e-9)))


def source_shape(dim: int,
                 bbox: tuple[float, float, float, float],
                 projection: ProjectionType,
                 maintain_dimensions: bool = False) -> tuple[int, int]:
    """``(rows, cols)`` of the equal-angle grid whose longest side is
    :func:`source_dim`, for rasterisers that take an explicit shape."""
    return projected_shape(bbox, 'none',
                           source_dim(dim, bbox, projection, maintain_dimensions))


#: The shared source grid has at most (this x *dim*)² cells and a longest side of
#: at most :data:`SHARED_SOURCE_MAX_SIDE` x *dim*: a near-polar Mercator box would
#: otherwise ask for a huge grid. A projection that needs more samples than that is
#: served from its own grid (:func:`shared_covers`). A cell budget rather than a
#: side cap: Norway (dim 600, 57-72 N) needs 596 x 1438 for Mercator, 0.86M cells,
#: which a 1200 px side cap refused, so cosine and Mercator left the shared grid.
SHARED_SOURCE_MAX_FACTOR = 2.0
SHARED_SOURCE_MAX_SIDE = 3.0


def shared_source_dim(dim: int,
                      bbox: tuple[float, float, float, float],
                      maintain_dimensions: bool = False) -> int:
    """Longest side of one equal-angle grid fine enough for every projection.

    The largest :func:`source_dim` over all projections, capped to
    (:data:`SHARED_SOURCE_MAX_FACTOR` x *dim*)² cells and a longest side of
    :data:`SHARED_SOURCE_MAX_SIDE` x *dim*. Work done on this grid (the base
    DEM read, the river carve) does not depend on the projection, so switching
    projection only resamples it down to the projection's :func:`source_shape`.
    Europa (dim 600): 936, Mercator's grid.
    """
    dim = max(1, int(dim))
    if maintain_dimensions:
        return dim
    best = min(max(source_dim(dim, bbox, p) for p in get_projection_info()),
               int(np.ceil(SHARED_SOURCE_MAX_SIDE * dim)))
    rows, cols = projected_shape(bbox, 'none', best)
    budget = (SHARED_SOURCE_MAX_FACTOR * dim) ** 2
    if rows * cols > budget:
        best = int(best * np.sqrt(budget / (rows * cols)))
    return max(dim, best)


def shared_source_shape(dim: int,
                        bbox: tuple[float, float, float, float],
                        maintain_dimensions: bool = False) -> tuple[int, int]:
    """``(rows, cols)`` of the :func:`shared_source_dim` grid."""
    return projected_shape(bbox, 'none', shared_source_dim(dim, bbox, maintain_dimensions))


def shared_covers(shared: tuple[int, int], shape: tuple[int, int]) -> bool:
    """Whether a grid of *shared* shape can be pooled down to *shape* (both axes)."""
    return int(shared[0]) >= int(shape[0]) and int(shared[1]) >= int(shape[1])


def fit_grid(arr: np.ndarray, shape: tuple[int, int], categorical: bool = False) -> np.ndarray:
    """Resample a 2-D (or H x W x C) grid to ``shape`` = (rows, cols): area
    averaging when shrinking, bilinear when growing, nearest for categorical."""
    rows, cols = int(shape[0]), int(shape[1])
    if arr.shape[:2] == (rows, cols):
        return arr
    if categorical:
        interp = cv2.INTER_NEAREST
    elif rows <= arr.shape[0] and cols <= arr.shape[1]:
        interp = cv2.INTER_AREA
    else:
        interp = cv2.INTER_LINEAR
    src = arr if arr.dtype in (np.float32, np.uint8) else arr.astype(np.float32)
    out = cv2.resize(src, (cols, rows), interpolation=interp)
    return out.astype(arr.dtype, copy=False) if arr.dtype != out.dtype else out


def verify_layer_alignment(shapes: dict, bbox: tuple[float, float, float, float],
                           projection: ProjectionType,
                           maintain_dimensions: bool,
                           rtol: float = 0.02) -> None:
    """Raise AssertionError if any layer's aspect ratio doesn't match the
    others.

    ``shapes`` maps a layer name to its ``(rows, cols)`` output shape.
    Resolution (pixel count) may legitimately differ between layers — only
    the aspect ratio (cols/rows) is required to match, within ``rtol``
    relative tolerance (default 2%, to absorb integer-rounding of pixel
    counts at different resolutions).

    This always does a cross-layer comparison (every layer's ratio must
    match every other layer's ratio) — the correctness guarantee that
    actually matters for the 3D output. It additionally checks against
    :func:`expected_aspect_ratio` for projections where that target is an
    exact match regardless of input shape or clip behaviour (mercator/
    lambert/equidistant/miller/gall). Skipped for the absolute check:
    'none'/'cosine' (their true aspect ratio depends on each layer's own
    input pixel shape — see expected_aspect_ratio's docstring) and
    'sinusoidal', 'laea' and 'lcc' (clip_nans trims their non-rectangular
    outlines to a bounding box that expected_aspect_ratio does not model
    exactly). The cross-layer comparison alone is sufficient and correct for
    all of them.

    Intended as a cheap runtime/test guard, not a hot-path check — call it
    where multiple layers for the same bbox/projection are assembled (e.g.
    the composite pipeline, or a debug/test harness), not per-request on
    every single layer fetch.
    """
    if not shapes:
        return

    ratios = {name: (cols / rows if rows else float('nan'))
              for name, (rows, cols) in shapes.items()}

    names = list(ratios)
    ref_ratio = ratios[names[0]]
    for name in names[1:]:
        if not np.isclose(ratios[name], ref_ratio, rtol=rtol):
            raise AssertionError(
                f"Layer aspect ratio mismatch: '{names[0]}'={ref_ratio:.4f} "
                f"vs '{name}'={ratios[name]:.4f} for projection={projection!r} "
                f"bbox={bbox} (shapes={shapes})"
            )

    if not maintain_dimensions and projection not in ('none', 'cosine', 'sinusoidal', 'laea', 'lcc'):
        expected = expected_aspect_ratio(bbox, projection)
        for name, ratio in ratios.items():
            if not np.isclose(ratio, expected, rtol=rtol):
                raise AssertionError(
                    f"Layer '{name}' aspect ratio {ratio:.4f} does not match "
                    f"expected {expected:.4f} for projection={projection!r} "
                    f"bbox={bbox} (shape={shapes[name]})"
                )
