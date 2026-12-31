"""Inverse sampling shared by the mercator, lambert, sinusoidal, miller and gall projections.

Split out of geo2stl/projections.py. The cylindrical projections call ``_sample_grid`` as
``sampling._sample_grid`` so one patch target (this module) reaches every caller.
"""

import numpy as np


def _sample_axis(x: np.ndarray, n: int, order: int):
    """Neighbour indices, weights and in-range flags along one axis of length *n*
    (see :func:`_sample_grid`). Returns ``(i0, i1, t, valid)``; ``i1`` and ``t``
    are None for order 0."""
    x = np.asarray(x, dtype=np.float64)
    if x.size and x.min() >= 0 and x.max() <= n - 1:   # the usual case (NaN fails both)
        valid, xc = None, x
    else:
        valid = (x >= 0) & (x <= n - 1)
        xc = np.where(valid, x, 0.0)                     # out-of-range: filled later
    if order == 0:
        return np.floor(xc + 0.5).astype(np.intp), None, None, valid
    # Cell (floor(x), floor(x) + 1); at x == n - 1 it is (n - 2, n - 1) with t = 1,
    # like scipy's mirrored edge (so a NaN in row n - 2 reaches row n - 1, as there).
    f = np.floor(xc)
    np.minimum(f, max(n - 2, 0), out=f)
    i0 = f.astype(np.intp)
    i1 = i0 + 1 if n > 1 else i0
    f -= xc
    np.negative(f, out=f)                                # t = x - i0, in [0, 1]
    return i0, i1, f.astype(np.float32), valid


def _take_lerp(a: np.ndarray, i0: np.ndarray, i1, t, axis: int) -> np.ndarray:
    """Gather ``a`` at ``i0`` along *axis* (order 0), or lerp between ``i0`` and
    ``i1`` with weight ``t`` (order 1). A 2-D index on axis 1 is per row."""
    def take(idx):
        if idx.ndim == 2:
            return np.take_along_axis(a, idx, axis=axis)
        return np.take(a, idx, axis=axis)
    lo = take(i0)
    if i1 is None:
        return lo
    hi = take(i1)
    hi -= lo          # NaN in either neighbour gives NaN, even at zero weight
    hi *= t
    hi += lo
    return hi


def _sample_grid(
    mat: np.ndarray,
    rows: np.ndarray,
    cols: np.ndarray,
    order: int,
    fill_value: float,
) -> np.ndarray:
    """Sample ``mat`` at row ``rows[i]`` and column ``cols[j]`` (1-D) or
    ``cols[i, j]`` (2-D); returns a float64 ``(len(rows), n_cols)`` grid.

    Drop-in for ``ndimage.map_coordinates(mat, [row_grid, col_grid], order=order,
    mode='constant', cval=fill_value)`` wherever the row coordinate depends only on
    the output row, which holds for every projection here. That lets each axis be
    interpolated in turn (two gathers and a lerp per axis, float32), with no float64
    copy of the input and no meshgrid: ~4x faster at dim 2000 (F-SPEED #8).

    Matches map_coordinates (tests/test_geo2stl/test_projections_remap.py):

    - order 0 takes index ``floor(x + 0.5)`` (ties round up): values are exact.
    - order 1 is bilinear over the cell ``(floor(x), floor(x) + 1)``. A NaN among the
      four neighbours gives NaN even at zero weight, as in scipy, so NaN masks are
      identical. Values differ by float32 rounding only (about 1 ulp of the value).
    - a coordinate outside ``[0, len - 1]`` (or NaN) gives ``fill_value``.

    Not cv2.remap: it quantises sub-pixel positions to 1/32 px for INTER_LINEAR,
    which shifted a steep synthetic DEM by up to 0.5 m against map_coordinates.
    """
    m, n = mat.shape
    i0, i1, tr, vr = _sample_axis(rows, m, order)
    j0, j1, tc, vc = _sample_axis(cols, n, order)
    src = mat if order == 0 else np.asarray(mat, dtype=np.float32)
    tmp = _take_lerp(src, i0, i1, None if tr is None else tr[:, None], axis=0)
    out = _take_lerp(tmp, j0, j1, tc, axis=1).astype(np.float64, copy=False)
    if vr is not None:
        out[~vr] = fill_value
    if vc is not None:
        out[np.broadcast_to(~vc, out.shape)] = fill_value
    return out
