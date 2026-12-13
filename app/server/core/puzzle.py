"""Cut a finished model into interlocking jigsaw pieces: one OBJ per piece + 3MFs.

Used by both the terrain puzzle export and the city model. Two cutting paths:

* **mask** (terrain-only models, the default when the caller passes the
  heightfield): each piece is meshed straight from the heightfield inside its
  outline (``numpy2stl.applications.puzzle.heightfield_pieces``) - no boolean
  engine, walls on the exact outline.
* **boolean** (city models, or ``method: "boolean"``): intersection of the
  watertight model with the jigsaw cutter prisms (``make_jigsaw_cutters`` +
  ``cut_jigsaw``).

Both verify that the pieces account for the whole model apart from the
clearance gaps. Then, per piece: the id ("r1c2") and a north arrow engraved
into the underside, mirrored so they read with the piece flipped over.

spec: ``cols`` + ``rows``, or ``piece_mm`` (largest piece side, e.g. the print bed:
the grid is chosen so every piece fits), or explicit ``col_edges_mm`` /
``row_edges_mm`` (cut positions from the west / south edge, ``[0, ..., size]``);
optional ``knob_width_mm``, ``knob_depth_mm`` (default: scaled to the piece
size), ``knob_shape`` (``notched``, the default: one wide rectangular tab across
most of each edge | ``dovetail`` | ``classic`` | ``rectangular`` | ``legacy``: the
square notch printed before 2026-09-27, so a reprinted piece fits an April 2026
print: every edge keeps a fixed corner margin ``knob_margin_mm`` (default 50), so
the slot is the edge length less twice that, the tab 2 x clearance narrower, both
``knob_depth_mm`` (default 10) deep, no gap along the rest of the edge;
``knob_width_mm`` is ignored),
``tabs_per_edge`` (1..4; notched only: default 2 when the smallest cell is at least
``TWO_TABS_MIN_MM`` = 120 mm, else 1, all pointing the same way, spaced evenly
(numpy2stl ``tab_centres``: equal necks), each at most ``0.9 * (cell / n) - 2 * depth - 4 *
clearance`` wide; other shapes use 1),
``clearance_mm`` (0.45), ``corner_radius_mm`` (0.5), ``chamfer_mm`` (0.4),
``method`` (``auto`` | ``mask`` | ``boolean``), ``engrave`` (default true),
``engrave_depth_mm`` (0.6), ``layout`` (default false) + ``bed_mm`` ([w, h],
default 220 x 220) + ``layout_gap_mm`` (5).

Printability defaults are for an FDM printer with a 0.4 mm nozzle (PLA): 0.3 mm
of clearance per side needed sanding, so the default is 0.45; every convex
corner is rounded (0.5 mm) because the printed groove's inside corners come out
round anyway; and each piece's bottom edge is bevelled (0.4 mm x 45 degrees) so
elephant's foot does not widen the first layers. ``fit_test_mesh`` builds a
small coupon with one joint per clearance in ``FIT_TEST_CLEARANCES_MM`` to find
the clearance a given printer needs.
"""

from __future__ import annotations

import math
import os
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import shapely
import trimesh
from numpy2stl import write3MF, writeOBJ
from numpy2stl.applications.puzzle import (
    engrave_underside,
    fit_test_pieces,
    heightfield_pieces,
    jigsaw_outlines,
    make_jigsaw_cutters,
    plate_layout,
    underside_marks,
    validate_edges,
)
from numpy2stl.processing.boolean import cut_jigsaw, mesh_volume

MAX_PIECES = 64
DEFAULT_BED_MM = (220.0, 220.0)   # Ender 220 x 220, the client default (decisions/frontend.md 2026-10-01)
ENGRAVE_DEPTH_MM = 0.6
DEFAULT_CLEARANCE_MM = 0.45   # per side; 0.3 needed sanding on a 0.4 mm nozzle (PLA)
CORNER_RADIUS_MM = 0.5        # rounds every convex corner of a piece outline
CHAMFER_MM = 0.4              # 45 degree bevel on the bottom edge, against elephant's foot
DEFAULT_KNOB_SHAPE = "notched"  # the user's choice (decisions/mesh-pipeline.md 2026-10-14)
# A piece's footprint is its cell plus one tab per axis (the checkerboard sends at most one
# tongue out of each axis of a piece), and that must fit the bed (decisions/mesh-pipeline.md
# 2026-12-12).
PIECE_MARGIN_MM = 5.0   # default limit: the bed's short side less this (skirt, brim)
MIN_TAB_MM = 10.0       # shallowest tab the fit rule will cut; below it the grid adds a row/column
MAX_TAB_DEPTH_MM = 15.0   # deepest automatic tab: deeper ones left too little width (Granada:
                          # 26.5 deep made two 25 mm tabs; 15 gives two ~48 mm, the user's choice)
MAX_TAB_WIDTH_MM = 100.0  # widest tab of any shape but legacy; n tabs on an edge share it
                          # (each at most 100 / n mm; the user's choice, 2026-12-12)
TWO_TABS_MIN_MM = 120.0   # notched cells at least this wide get two tabs per edge (2026-12-12)
MAX_TABS_PER_EDGE = 4
FIT_TEST_CLEARANCES_MM = (0.2, 0.3, 0.4, 0.45, 0.5)
FIT_TEST_PIECE_MM = 30.0


def spec_mm(spec: dict, key: str, default: float) -> float:
    """``spec[key]`` as a float; missing or null means ``default`` (0 is kept)."""
    value = spec.get(key)
    return default if value is None else float(value)


@dataclass
class Heightfield:
    """The terrain-only model as a heightfield, for the mask path.

    ``z_mm`` row 0 north, pixel (i, j) at x = j*s, y = (H-1-i)*s; floor at z = 0.
    """

    z_mm: np.ndarray
    mm_per_px: float
    max_error: float

    @property
    def extents(self) -> tuple[float, float, float]:
        h, w = self.z_mm.shape
        return ((w - 1) * self.mm_per_px, (h - 1) * self.mm_per_px, float(self.z_mm.max()))


def piece_limit(spec: dict) -> float:
    """Largest piece side, tab included: ``piece_mm``, else the bed's short side less
    ``PIECE_MARGIN_MM``."""
    if spec.get("piece_mm"):
        return float(spec["piece_mm"])
    return min(_bed(spec)) - PIECE_MARGIN_MM


def fit_depth(xs: np.ndarray, ys: np.ndarray, spec: dict) -> float:
    """Deepest tab that keeps the largest cell plus its tab within ``piece_limit``.

    At least ``MIN_TAB_MM``; unbounded (inf) when the cell alone is over the limit, as
    with a hand-picked terrain grid larger than the bed: no tab depth makes that fit.
    """
    # Only a cut axis carries tabs (tongues across a column edge grow the piece in x, across
    # a row edge in y); an uncut axis may use the whole limit.
    cut = [float(np.diff(a).max()) for a in (xs, ys) if len(a) > 2]
    if not cut:
        return math.inf
    room = piece_limit(spec) - max(cut)
    return math.inf if room < 0 else max(room, MIN_TAB_MM)


def plan_grid(width_mm: float, depth_mm: float, spec: dict) -> tuple[int, int]:
    """(cols, rows): explicit edges, else ``cols`` + ``rows``, else from ``piece_mm``.

    From ``piece_mm`` (``piece_limit``) an axis that already fits the limit is not cut
    (one piece, no tab on that axis); a longer one leaves each cell room for a
    ``MIN_TAB_MM`` tab: a 600 mm model on a 215 mm limit is 3 x 3 cells of 200 mm with
    15 mm tabs, a 210 mm side on that limit is 1 cell. Same rule as the client's
    ``print-scale.js::piecesNeeded``.
    """
    cols = len(spec["col_edges_mm"]) - 1 if spec.get("col_edges_mm") else None
    rows = len(spec["row_edges_mm"]) - 1 if spec.get("row_edges_mm") else None
    if spec.get("cols") and spec.get("rows"):
        cols, rows = cols or int(spec["cols"]), rows or int(spec["rows"])
    limit = piece_limit(spec)
    cell = max(limit - MIN_TAB_MM, 1.0)

    def _n(size: float) -> int:
        return 1 if size <= limit else max(1, math.ceil(size / cell))

    return cols or _n(width_mm), rows or _n(depth_mm)


def grid_edges(width_mm: float, depth_mm: float, spec: dict) -> tuple[np.ndarray, np.ndarray]:
    """Cut positions (validated explicit edges, else an even split) along x and y."""
    cols, rows = plan_grid(width_mm, depth_mm, spec)
    xs = (validate_edges(spec["col_edges_mm"], width_mm, cols, "col_edges_mm")
          if spec.get("col_edges_mm") else np.linspace(0.0, width_mm, cols + 1))
    ys = (validate_edges(spec["row_edges_mm"], depth_mm, rows, "row_edges_mm")
          if spec.get("row_edges_mm") else np.linspace(0.0, depth_mm, rows + 1))
    return xs, ys


KNOB_WIDTH_FRACTION = 0.3    # of the smallest piece side: the default and the cap
KNOB_DEPTH_FRACTION = 0.15
NOTCH_MARGIN_FRACTION = 0.05  # notched: extra corner margin beyond the fit rule
# legacy: make_puzzle_model(b=200, m=50, base_n=10) -> notch edge - 2m wide, base_n deep
LEGACY_MARGIN_MM = 50.0
LEGACY_DEPTH_MM = 10.0
LEGACY_MIN_SLOT_MM = 10.0  # numpy2stl LEGACY_MIN_SLOT: below it the margin is edge / 4


def tabs_per_edge(xs: np.ndarray, ys: np.ndarray, spec: dict) -> int:
    """Tabs on each interior edge: ``notched`` only; the spec's ``tabs_per_edge`` (1..4),
    else 2 when the smallest cell is at least ``TWO_TABS_MIN_MM``, else 1."""
    if (spec.get("knob_shape") or DEFAULT_KNOB_SHAPE) != "notched":
        return 1
    if spec.get("tabs_per_edge"):
        return max(1, min(MAX_TABS_PER_EDGE, int(spec["tabs_per_edge"])))
    piece = float(min(np.diff(xs).min(), np.diff(ys).min()))
    return 2 if piece >= TWO_TABS_MIN_MM else 1


def knob_size(xs: np.ndarray, ys: np.ndarray, spec: dict) -> tuple[float, float]:
    """Knob width and depth: the request's, capped to fit the smallest piece.

    Unset (or 0) means the cap itself, so the knob scales with the piece: a fixed
    20 mm knob was a sliver on a 180 mm piece. A ``notched`` tab is as wide as the
    fit rule allows (numpy2stl ``jigsaw_outlines``: depth + width / 2 + 2 *
    clearance < piece / 2) less a 5 % corner margin, so it spans about 60 % of the
    edge. A ``legacy`` notch is 10 mm deep by default and its width follows each
    edge (``knob_margin_mm``, see the module docstring); the width returned is
    the slot on the shortest edge, for the report. The client preview applies the same rule (``puzzle-cuts.js::knobSize``).

    With ``n = tabs_per_edge`` tabs per edge (notched), the width cap is the same rule on
    the segment ``piece / n``: ``0.9 * (piece / n) - 2 * depth - 4 * clearance``; depth
    still follows the whole piece.

    Every shape but ``legacy`` is also held to ``fit_depth``, so cell plus tab fits the
    bed; a shallower notched tab is wider, since the fit rule leaves it more room, up to
    ``MAX_TAB_WIDTH_MM`` shared by the edge's tabs (two tabs: 50 mm each).
    """
    piece = float(min(np.diff(xs).min(), np.diff(ys).min()))
    shape = spec.get("knob_shape") or DEFAULT_KNOB_SHAPE
    n = tabs_per_edge(xs, ys, spec)
    cap_d = KNOB_DEPTH_FRACTION * piece
    if shape != "legacy":
        cap_d = min(cap_d, fit_depth(xs, ys, spec))
    default_d = LEGACY_DEPTH_MM if shape == "legacy" else min(cap_d, MAX_TAB_DEPTH_MM)
    depth = min(float(spec.get("knob_depth_mm") or default_d), cap_d)
    if shape == "legacy":
        margin = legacy_margin(spec)
        if piece - 2 * margin < LEGACY_MIN_SLOT_MM:
            margin = piece / 4
        return piece - 2 * margin, depth
    if shape == "notched":
        clearance = spec_mm(spec, "clearance_mm", DEFAULT_CLEARANCE_MM)
        cap_w = max(piece / n * (1 - 2 * NOTCH_MARGIN_FRACTION) - 2 * depth - 4 * clearance, 0.0)
    else:
        cap_w = KNOB_WIDTH_FRACTION * piece
    cap_w = min(cap_w, MAX_TAB_WIDTH_MM / n)
    return min(float(spec.get("knob_width_mm") or cap_w), cap_w), depth


def legacy_margin(spec: dict) -> float:
    """``legacy`` corner margin: the request's ``knob_margin_mm`` or the April 2026 50 mm."""
    return spec_mm(spec, "knob_margin_mm", LEGACY_MARGIN_MM)


def choose_method(spec: dict, terrain_only: bool) -> str:
    """``mask`` for a terrain-only model unless the request forces ``boolean``."""
    method = str(spec.get("method") or "auto")
    if method not in ("auto", "mask", "boolean"):
        raise ValueError(f"Unknown puzzle method {method!r} (auto, mask or boolean)")
    if method == "mask" and not terrain_only:
        raise ValueError("Mask cutting needs a terrain-only model; use method 'boolean'")
    if method == "auto":
        return "mask" if terrain_only else "boolean"
    return method


def _bed(spec: dict) -> tuple[float, float]:
    bed = spec.get("bed_mm") or DEFAULT_BED_MM
    return float(bed[0]), float(bed[1])


def cut_pieces(spec: dict, mesh: trimesh.Trimesh | None = None,
               heightfield: Heightfield | None = None,
               progress: Callable[[int, str], None] | None = None) -> tuple[dict, dict]:
    """Pieces {key: (vertices, faces)} in the model frame (min corner at the origin), and info.

    Pass ``heightfield`` for a terrain-only model (enables the mask path) and/or
    the finished ``mesh`` (needed for the boolean path).
    """
    method = choose_method(spec, heightfield is not None)
    if method == "boolean" and mesh is None:
        raise ValueError("Boolean puzzle cutting needs the finished model mesh")
    ext = heightfield.extents if method == "mask" else tuple(float(e) for e in mesh.extents)
    xs, ys = grid_edges(ext[0], ext[1], spec)
    cols, rows = len(xs) - 1, len(ys) - 1
    if cols * rows > MAX_PIECES:
        raise ValueError(f"Maximum {MAX_PIECES} pieces (got {cols} x {rows})")
    knob_w, knob_d = knob_size(xs, ys, spec)
    n_tabs = tabs_per_edge(xs, ys, spec)
    shape = str(spec.get("knob_shape") or DEFAULT_KNOB_SHAPE)
    clearance = spec_mm(spec, "clearance_mm", DEFAULT_CLEARANCE_MM)
    radius = spec_mm(spec, "corner_radius_mm", CORNER_RADIUS_MM)
    chamfer = spec_mm(spec, "chamfer_mm", CHAMFER_MM)
    if progress:
        progress(60, f"Cutting {cols} x {rows} jigsaw pieces ({method})...")
    t0 = time.perf_counter()
    # notched is numpy2stl's rectangular tab at the width knob_size gives it
    kw = dict(knob_shape="rectangular" if shape == "notched" else shape,
              col_edges=xs, row_edges=ys, corner_radius=radius,
              knob_margin=legacy_margin(spec) if shape == "legacy" else None,
              tabs_per_edge=n_tabs)
    if method == "mask":
        outlines = jigsaw_outlines(ext[0], ext[1], cols, rows, knob_w, knob_d, clearance, **kw)
        pieces = heightfield_pieces(heightfield.z_mm, outlines, heightfield.max_error,
                                    mm_per_px=heightfield.mm_per_px, floor=0.0,
                                    chamfer=chamfer)
    else:
        outlines = jigsaw_outlines(ext[0], ext[1], cols, rows, knob_w, knob_d, clearance,
                                   border=0.0, **kw)
        lo = mesh.bounds[0]
        # The bevel starts at the model's own floor (z is not shifted below).
        cutters = make_jigsaw_cutters(ext[0], ext[1], cols, rows, knob_w, knob_d, clearance,
                                      z0=lo[2] - 1.0, z1=lo[2] + ext[2] + 10.0,
                                      chamfer=chamfer, floor=lo[2], **kw)
        pieces = cut_jigsaw(mesh.vertices - [lo[0], lo[1], 0.0], mesh.faces, cutters)
    info = {"cols": cols, "rows": rows, "pieces": len(pieces), "method": method,
            "knob_shape": shape, "knob_width_mm": round(knob_w, 2),
            "knob_depth_mm": round(knob_d, 2), "tabs_per_edge": n_tabs,
            "clearance_mm": clearance,
            "corner_radius_mm": radius, "chamfer_mm": chamfer,
            "col_edges_mm": [round(float(x), 2) for x in xs],
            "row_edges_mm": [round(float(y), 2) for y in ys],
            "seconds": {"cut": round(time.perf_counter() - t0, 2)}}
    info["volume"] = volume_check(pieces, mesh=mesh if method == "boolean" else None,
                                  heightfield=heightfield if method == "mask" else None)

    if spec.get("engrave", True):
        if progress:
            progress(78, "Engraving piece ids...")
        t0 = time.perf_counter()
        depth = float(spec.get("engrave_depth_mm") or ENGRAVE_DEPTH_MM)
        engraved, skipped = 0, []
        rect = shapely.box(0.0, 0.0, ext[0], ext[1])
        for key, (v, f) in pieces.items():
            marks = underside_marks(key, outlines[key].intersection(rect))
            # Skip a piece too small for legible marks, or whose base is too thin.
            if marks is None or _min_top(v, f) < depth + 0.4:
                skipped.append(key)
                continue
            pieces[key] = engrave_underside(v, f, marks, depth=depth, floor=0.0)
            engraved += 1
        info["engraved"] = {"pieces": engraved, "depth_mm": depth, "skipped": skipped}
        info["seconds"]["engrave"] = round(time.perf_counter() - t0, 2)
    return pieces, info


def fit_test_mesh(spec: dict) -> trimesh.Trimesh:
    """The fit-test coupon: one two-piece joint per clearance in ``FIT_TEST_CLEARANCES_MM``.

    Same knob shape, corner radius and chamfer as the puzzle ``spec`` would get,
    on ``FIT_TEST_PIECE_MM`` squares (knob scaled to that piece, as ``knob_size``
    does; the request's own knob mm are for the real pieces and ignored). Each
    piece has its clearance engraved underneath. Print it once, then export with
    the clearance of the joint that slides together without sanding.
    """
    shape = str(spec.get("knob_shape") or DEFAULT_KNOB_SHAPE)
    edges = np.array([0.0, FIT_TEST_PIECE_MM, 2 * FIT_TEST_PIECE_MM])
    knob_w, knob_d = knob_size(edges, edges[:2], {
        "knob_shape": shape, "clearance_mm": max(FIT_TEST_CLEARANCES_MM)})
    pieces = fit_test_pieces(
        FIT_TEST_CLEARANCES_MM, knob_w, knob_d,
        knob_shape="rectangular" if shape == "notched" else shape, piece=FIT_TEST_PIECE_MM,
        corner_radius=spec_mm(spec, "corner_radius_mm", CORNER_RADIUS_MM),
        chamfer=spec_mm(spec, "chamfer_mm", CHAMFER_MM))
    return trimesh.util.concatenate(
        [trimesh.Trimesh(v, f, process=False) for v, f in pieces.values()])


def _min_top(v, f) -> float:
    """Lowest point of the piece's upward-facing surface (its thinnest spot)."""
    m = trimesh.Trimesh(v, f, process=False)
    up = m.face_normals[:, 2] > 0.1
    return float(m.triangles_center[up, 2].min()) if up.any() else float(m.bounds[1, 2])


def volume_check(pieces: dict, mesh: trimesh.Trimesh | None = None,
                 heightfield: Heightfield | None = None) -> dict:
    """Volume kept by the cut (before engraving) and pieces that are not closed.

    ``kept`` is pieces / model, clearance gaps included, so it is the figure the
    ">= 99 % of the volume" success criterion reads. The cutters already refuse a
    cut that loses more than 1 % *beyond* the gaps (numpy2stl ``max_loss``).
    """
    if mesh is not None:
        model = float(mesh.volume)
    else:   # the heightfield's volume above z = 0: mean of each cell's four corners
        z, s = heightfield.z_mm, heightfield.mm_per_px
        model = float((z[:-1, :-1] + z[1:, :-1] + z[:-1, 1:] + z[1:, 1:]).sum()) * s * s / 4.0
    total, open_ = 0.0, []
    for key, (v, f) in pieces.items():
        total += abs(mesh_volume(v, f))
        e = np.sort(np.asarray(f)[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1).astype(np.int64)
        _, uses = np.unique(e[:, 0] * len(v) + e[:, 1], return_counts=True)
        if (uses % 2).any():
            open_.append(key)
    return {"model_mm3": round(model, 1), "pieces_mm3": round(total, 1),
            "kept": round(total / model, 5) if model > 0 else 0.0, "open_pieces": open_}


def cut_to_zip(mesh: trimesh.Trimesh | None, spec: dict, name: str, zf: zipfile.ZipFile,
               progress: Callable[[int, str], None] | None = None,
               heightfield: Heightfield | None = None,
               pieces_path: str | None = None) -> dict:
    """Write ``puzzle/<name>_r<row>c<col>.obj``, ``<name>_puzzle.3mf`` (pieces in
    place) and, with ``layout``, ``<name>_plate<N>.3mf`` (pieces spread on the bed).

    With ``pieces_path`` the same final pieces (after engraving) are also written as one
    parts file, part names = bare piece keys (``r1c1``), and ``info["piece_info"]`` lists
    ``{key, bbox_mm: [w, d, h]}``. Frame: x east, y north, min corner at x = y = 0,
    z up, base at 0."""
    t0 = time.perf_counter()
    pieces, info = cut_pieces(spec, mesh=mesh, heightfield=heightfield, progress=progress)
    if pieces_path:
        info["piece_info"] = write_pieces_file(pieces, pieces_path)
    if progress:
        progress(85, "Writing pieces...")
    for key, vf in pieces.items():
        with zf.open(f"puzzle/{name}_{key}.obj", "w", force_zip64=True) as out:
            writeOBJ(out, {f"{name}_{key}": vf})
    _write_3mf(zf, f"{name}_puzzle.3mf", {f"{name}_{k}": vf for k, vf in pieces.items()})
    if spec.get("layout"):
        bed_w, bed_h = _bed(spec)
        plates, oversize = plate_layout(pieces, bed_w, bed_h,
                                        gap=float(spec.get("layout_gap_mm") or 5.0))
        for n, plate in enumerate(plates, start=1):
            _write_3mf(zf, f"{name}_plate{n}.3mf", {f"{name}_{k}": vf for k, vf in plate.items()})
        info["layout"] = {"bed_mm": [bed_w, bed_h], "plates": len(plates),
                          "oversize": oversize}
    info["seconds"]["total"] = round(time.perf_counter() - t0, 2)
    return info


def write_pieces_file(pieces: dict, path: str) -> list[dict]:
    """Write ``{key: (vertices, faces)}`` as one parts file; return ``[{key, bbox_mm}]``."""
    from types import SimpleNamespace

    from numpy2stl.io import write_parts_file
    write_parts_file({k: SimpleNamespace(vertices=v, faces=f) for k, (v, f) in pieces.items()},
                     path)
    out = []
    for key, (v, f) in pieces.items():
        if len(f):
            ext = np.ptp(np.asarray(v, dtype=float), axis=0)
            out.append({"key": key, "bbox_mm": [round(float(e), 2) for e in ext]})
    return out


def _write_3mf(zf: zipfile.ZipFile, arcname: str, meshes: dict) -> None:
    fd, tmp = tempfile.mkstemp(suffix=".3mf")
    os.close(fd)
    try:
        write3MF(tmp, meshes)
        zf.write(tmp, arcname, compress_type=zipfile.ZIP_STORED)   # already a zip
    finally:
        os.unlink(tmp)
