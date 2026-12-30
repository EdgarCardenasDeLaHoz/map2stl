"""Manifold / trimesh helpers: contact splitting, lossless simplify."""

from __future__ import annotations

import logging
import math

import manifold3d as mf
import numpy as np
import trimesh
from numpy2stl.processing.boolean import from_manifold, to_manifold

from city2stl.citymodel.scale import Mesh

logger = logging.getLogger(__name__)

def _manifold(mesh: Mesh) -> mf.Manifold:
    return to_manifold(*mesh, strict=False)


CONTACT_SPLIT_MM = 1e-3   # separation given to solids that touch at a point or edge


def _to_trimesh(m: mf.Manifold) -> trimesh.Trimesh:
    v, f = from_manifold(m)
    return trimesh.Trimesh(_separate_contacts(v, f), f, process=False)


def _separate_contacts(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    """Pull apart vertices that share a position (solids touching at a corner/edge).

    manifold3d keeps such contacts as distinct vertices, so its mesh is closed, but
    STL has no indices: any reader welds them back into edges used four times.
    Moving each copy ``CONTACT_SPLIT_MM`` towards its own faces (far below print
    resolution) keeps the file watertight after welding.
    """
    # Compared as STL stores them (float32): positions that differ only below
    # that precision are welded by every reader too. Grouped by a lexsort of the
    # float32 bit patterns (+0.0 folds -0.0 into 0.0): np.unique(axis=0) sorted
    # the rows as void records, 5x slower on a 1 M-vertex model.
    if not len(v):
        return v
    b = (v.astype(np.float32) + np.float32(0.0)).view(np.uint32)
    order = np.lexsort((b[:, 2], b[:, 1], b[:, 0]))
    sb = b[order]
    new = np.ones(len(sb), bool)
    new[1:] = (sb[1:] != sb[:-1]).any(axis=1)
    inv = np.empty(len(v), np.int64)
    inv[order] = np.cumsum(new) - 1
    dup = np.bincount(inv)[inv] > 1
    if not dup.any():
        return v
    # Mean centre of each duplicated vertex's triangle fan (only those faces).
    touch = f[dup[f].any(axis=1)]
    tri_c = v[touch].mean(axis=1)
    ids = touch.ravel()
    n = np.bincount(ids, minlength=len(v))
    centre = np.column_stack([np.bincount(ids, weights=np.repeat(tri_c[:, k], 3), minlength=len(v))
                              for k in range(3)])
    d = centre[dup] / np.maximum(n[dup], 1)[:, None] - v[dup]
    d /= np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
    # Copies whose fans point the same way would land together again: the k-th
    # copy of a position moves (k + 1) steps.
    group = inv[dup]
    order = np.argsort(group, kind="stable")
    first = np.searchsorted(group[order], group[order])
    rank = np.empty(len(group), np.int64)
    rank[order] = np.arange(len(group)) - first
    out = v.copy()
    out[dup] += (CONTACT_SPLIT_MM * (rank + 1))[:, None] * d
    return out


def welded_watertight(mesh: trimesh.Trimesh) -> bool:
    """Watertight as an STL reader sees it: coincident vertices merged."""
    w = trimesh.Trimesh(mesh.vertices, mesh.faces, process=True)
    return bool(w.is_watertight)


def _signed_volume(v: np.ndarray, f: np.ndarray) -> float:
    t = v[f]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def lossless_simplify(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Merge coplanar regions without moving any surface (numpy2stl, verified here).

    Flat roofs, walls, the base and flat ground collapse to few triangles; the
    result keeps only original vertices. Returns the input if the check fails.
    """
    from numpy2stl.processing.simplify import simplify_mesh_surfaces

    v = np.asarray(mesh.vertices)
    f0 = np.asarray(mesh.faces)
    faces = simplify_mesh_surfaces(v, f0)
    # Closed = every edge used an even number of times. Solids that touch along an
    # edge (a building flush with a wall) share it four times once coincident
    # vertices are welded - exactly as they do in any STL - which is not a hole.
    # Checked on the index arrays (1-D edge keys, signed-volume sum): trimesh's
    # edges/volume properties cost more than the simplification itself.
    e = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1).astype(np.int64)
    _, uses = np.unique(e[:, 0] * len(v) + e[:, 1], return_counts=True)
    if not (uses % 2).any() and math.isclose(_signed_volume(v, faces), _signed_volume(v, f0),
                                             rel_tol=1e-6):
        out = trimesh.Trimesh(v, faces, process=False)
        out.remove_unreferenced_vertices()
        return out
    logger.warning("lossless simplification failed its check; keeping the full mesh")
    return mesh
