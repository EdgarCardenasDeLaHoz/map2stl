"""Building solids with pitched roofs, in model millimetres.

A pitched roof over a convex footprint is the lower envelope of one plane per eave
edge, each rising from its edge at a common slope: with every edge that is a
hipped roof (a pyramid on a square), with only the edges along the ridge it is a
gabled roof whose gable ends are vertical walls. The top surface is triangulated
with the plane intersections (ridges, hips) as constrained edges, so every facet
is exactly planar and every vertex is on the roof.

Concave footprints are split into convex pieces (Hertel-Mehlhorn), each roofed at
the building's slope; their union gives cross-gables and valleys. Domes, onions and
cones are surfaces of revolution over the footprint's largest inscribed circle.

OSM tags used: ``roof:shape``, ``roof:height``, ``roof:orientation`` (along|across
the long axis), ``roof:direction`` (compass bearing a skillion faces, downslope).
"""

from __future__ import annotations

import math

import numpy as np
import shapely
from numpy2stl.core.extrude import close_surface, orient_ccw, prism
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient
from shapely.ops import polylabel

Mesh = tuple[np.ndarray, np.ndarray]

HIPPED = {"hipped", "half-hipped", "mansard", "pyramidal", "side_hipped"}
REVOLVED = {"dome", "onion", "cone", "round"}
REVOLVE_SEGMENTS = 32


def _edges(poly: Polygon) -> tuple[np.ndarray, np.ndarray]:
    ring = np.asarray(orient(poly, 1.0).exterior.coords)
    return ring[:-1], ring[1:]


def _long_axis(poly: Polygon) -> np.ndarray:
    """Unit vector along the minimum rotated rectangle's long side."""
    c = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:3]
    a, b = c[1] - c[0], c[2] - c[1]
    v = a if np.linalg.norm(a) >= np.linalg.norm(b) else b
    return v / max(np.linalg.norm(v), 1e-12)


def _planes(p: Polygon, slope: float, ridge_axis: np.ndarray | None,
            outline: Polygon | None = None) -> np.ndarray:
    """(k, 3) planes z = a x + b y + c rising inward from the eave edges.

    ``ridge_axis`` None: every edge (hipped); otherwise only edges within 30 degrees
    of the axis (gabled; the others become vertical gable walls). With ``outline``
    (``p`` is a convex piece of it), only edges on the outline are eaves: the cuts
    between pieces are not, so neighbouring pieces meet in a valley, not a notch.
    """
    p0, p1 = _edges(p)
    d = p1 - p0
    length = np.linalg.norm(d, axis=1)
    keep = length > 1e-9
    if ridge_axis is not None:
        cos = np.abs(d @ ridge_axis) / np.maximum(length, 1e-12)
        keep &= cos > math.cos(math.radians(30))
    if outline is not None:
        mid = (p0 + p1) / 2
        keep &= shapely.distance(outline.boundary, shapely.points(mid)) < 1e-6
        if outline.interiors:
            # Clipping a piece's overlap hair back to a courtyard corner leaves ~1e-4 mm
            # slivers on the neighbour's courtyard edge; as eaves they would flatten it.
            keep &= length > 1e-3
    p0, d, length = p0[keep], d[keep], length[keep]
    n = np.column_stack([-d[:, 1], d[:, 0]]) / length[:, None]     # inward for a CCW ring
    return np.column_stack([slope * n, -slope * (n * p0).sum(1)])


def _envelope_top(p: Polygon, planes: np.ndarray, rise_mm: float) -> Mesh | None:
    """Triangulated top surface z = min(planes, rise) over convex ``p``, above z = 0.

    The cap at ``rise_mm`` is one more (horizontal) plane. Each plane's region is
    convex; regions are triangulated separately after inserting their neighbours'
    vertices on shared edges, so the surface is conforming (no T-junctions) without
    a global constrained triangulation (Triangle aborts the process on the sliver
    segments this arrangement can produce).
    """
    planes = np.vstack([planes, [0.0, 0.0, rise_mm]]) if np.isfinite(rise_mm) else planes
    base = np.asarray(orient(p, 1.0).exterior.coords)[:-1]
    regions = []
    for i, (a, b, c) in enumerate(planes):
        ring = base
        for j, (a2, b2, c2) in enumerate(planes):
            if i == j:
                continue
            # keep where plane i <= plane j (ties go to the lower index)
            eps = 1e-12 if j < i else 0.0
            ring = _clip_halfplane(ring, a - a2, b - b2, c - c2 + eps)
            if not len(ring):
                break
        if len(ring) >= 3:
            g = Polygon(ring)
            if g.area > 1e-9:
                regions.append(g)
    if not regions:
        return None
    rings = [np.round(np.asarray(g.exterior.coords)[:-1], 9) for g in regions]
    allv = np.unique(np.concatenate(rings), axis=0)
    tris = []
    for ring in rings:
        pts = []
        for k in range(len(ring)):
            a, b = ring[k], ring[(k + 1) % len(ring)]
            pts.append(a)
            ab = b - a
            L2 = float(ab @ ab)
            if L2 < 1e-18:
                continue
            t = ((allv - a) @ ab) / L2
            off = np.abs((allv[:, 0] - a[0]) * ab[1] - (allv[:, 1] - a[1]) * ab[0]) / math.sqrt(L2)
            on = (t > 1e-9) & (t < 1 - 1e-9) & (off < 1e-7)
            pts.extend(allv[on][np.argsort(t[on])])
        poly = Polygon(pts)
        if not poly.is_valid or poly.area <= 1e-12:
            poly = shapely.make_valid(poly)
        t = shapely.get_coordinates(shapely.constrained_delaunay_triangles(poly)).reshape(-1, 4, 2)[:, :3]
        tris.append(t)
    tri = np.concatenate(tris)
    if not len(tri):
        return None
    v2, inv = np.unique(np.round(tri.reshape(-1, 2), 9), axis=0, return_inverse=True)
    f = inv.ravel().reshape(-1, 3)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    z = (v2 @ planes[:, :2].T + planes[:, 2]).min(axis=1)
    top = np.column_stack([v2, np.maximum(z, 0.0)])
    return top, orient_ccw(top, f)


def _clip_halfplane(ring: np.ndarray, a: float, b: float, c: float) -> np.ndarray:
    """Convex open ring (n, 2) clipped to {a x + b y + c <= 0} (Sutherland-Hodgman)."""
    if abs(a) < 1e-15 and abs(b) < 1e-15:
        return ring if c <= 0 else ring[:0]
    s = ring @ np.array([a, b]) + c
    out = []
    n = len(ring)
    for k in range(n):
        p, q, sp, sq = ring[k], ring[(k + 1) % n], s[k], s[(k + 1) % n]
        if sp <= 0:
            out.append(p)
        if (sp < 0) != (sq < 0) and sp != sq and sp != 0 and sq != 0:
            out.append(p + (q - p) * (sp / (sp - sq)))
    return np.array(out) if len(out) >= 3 else ring[:0]


def _halfplane(big: Polygon, a: float, b: float, c: float) -> Polygon:
    """{a x + b y + c <= 0} clipped to ``big``."""
    if abs(a) < 1e-15 and abs(b) < 1e-15:
        return big if c <= 0 else Polygon()
    x0, y0, x1, y1 = big.bounds
    corners = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    s = corners @ np.array([a, b]) + c
    pts = []
    for k in range(4):
        p, q, sp, sq = corners[k], corners[(k + 1) % 4], s[k], s[(k + 1) % 4]
        if sp <= 0:
            pts.append(p)
        if (sp < 0) != (sq < 0) and sp != sq:
            pts.append(p + (q - p) * (sp / (sp - sq)))
    return Polygon(pts) if len(pts) >= 3 else Polygon()


def convex_pieces(poly: Polygon) -> list[Polygon]:
    """Hertel-Mehlhorn: triangulate, then drop diagonals while pieces stay convex."""
    poly = orient(poly, 1.0)
    if poly.area >= poly.convex_hull.area * (1 - 1e-9):
        return [poly]
    tris = list(shapely.get_parts(shapely.constrained_delaunay_triangles(poly)))
    pieces = [orient(t, 1.0) for t in tris if t.area > 1e-12]
    # pairs found not mergeable stay so until a piece changes: keyed by piece id
    stamp = list(range(len(pieces)))
    nxt = len(pieces)
    bounds = [p.bounds for p in pieces]
    dead: set[tuple[int, int]] = set()
    merged = True
    while merged and len(pieces) > 1:
        merged = False
        for i in range(len(pieces)):
            for j in range(i + 1, len(pieces)):
                key = (stamp[i], stamp[j])
                if key in dead:
                    continue
                a, b = bounds[i], bounds[j]
                if a[0] > b[2] + 1e-9 or b[0] > a[2] + 1e-9 or a[1] > b[3] + 1e-9 or b[1] > a[3] + 1e-9:
                    dead.add(key)
                    continue
                if pieces[i].intersection(pieces[j]).length <= 1e-9:
                    dead.add(key)
                    continue
                u = shapely.union(pieces[i], pieces[j])
                if u.geom_type == "Polygon" and u.area >= u.convex_hull.area * (1 - 1e-9):
                    pieces[i] = orient(u.simplify(0), 1.0)
                    bounds[i] = pieces[i].bounds
                    stamp[i] = nxt
                    nxt += 1
                    del pieces[j], stamp[j], bounds[j]
                    merged = True
                    break
                dead.add(key)
            if merged:
                break
    return pieces


CUT_OVERLAP_MM = 0.01   # how far a piece reaches into its neighbour (SNAP_MM)


def _grow_across_cuts(piece: Polygon, outline: Polygon) -> Polygon:
    """``piece`` with a low point-bump over each cut to a neighbouring piece.

    Touching pieces union as separate shells (face to face), so each reaches
    ``CUT_OVERLAP_MM`` into its neighbour at the middle of every cut. Only interior
    points are added: the outline vertices stay where the footprint has them, on
    the precision grid. A buffer moved them off the grid along the outline by
    ~1e-4 mm, below what float32 (STL) resolves at city coordinates, and the merged
    model with neighbouring buildings was no longer watertight.
    """
    ring = np.asarray(orient(piece, 1.0).exterior.coords)[:-1]
    nxt = np.roll(ring, -1, axis=0)
    mid = (ring + nxt) / 2
    cut = shapely.distance(outline.boundary, shapely.points(mid)) > 1e-6
    if not cut.any():
        return piece
    d = nxt - ring
    length = np.maximum(np.linalg.norm(d, axis=1), 1e-12)
    out_n = np.column_stack([d[:, 1], -d[:, 0]]) / length[:, None]   # outward for CCW
    for h in (CUT_OVERLAP_MM, CUT_OVERLAP_MM / 10):
        pts = []
        for k in range(len(ring)):
            pts.append(ring[k])
            if cut[k]:
                pts.append(mid[k] + out_n[k] * min(h, length[k] / 4))
        pts = np.asarray(pts)
        e = np.roll(pts, -1, axis=0) - pts
        turn = e[:, 0] * np.roll(e, -1, axis=0)[:, 1] - e[:, 1] * np.roll(e, -1, axis=0)[:, 0]
        grown = Polygon(pts)
        # stays convex (``_envelope_top`` clips a convex ring) and inside the outline
        if (turn > -1e-12).all() and grown.is_valid and outline.covers(grown):
            return grown
    return piece


def _revolved(center: np.ndarray, radius: float, z0: float, rise: float, shape: str) -> Mesh:
    """Closed dome / onion / cone over a circle, base at z0."""
    n = REVOLVE_SEGMENTS
    t = np.linspace(0.0, 1.0, 9)[:-1]                          # profile samples, apex added
    if shape == "cone":
        rho, z = 1.0 - t, t
    elif shape == "onion":
        rho = np.where(t < 0.35, 1.0 + 0.25 * np.sin(t / 0.35 * np.pi), (1 - t) / 0.65 * 0.9)
        z = t
    else:                                                       # dome / round
        ang = t * np.pi / 2
        rho, z = np.cos(ang), np.sin(ang)
    th = np.linspace(0, 2 * np.pi, n, endpoint=False)
    rings = [np.column_stack([center[0] + radius * r * np.cos(th), center[1] + radius * r * np.sin(th),
                              np.full(n, z0 + rise * zz)]) for r, zz in zip(rho, z, strict=True)]
    v = np.vstack(rings + [[center[0], center[1], z0 + rise], [center[0], center[1], z0]])
    apex, base = len(v) - 2, len(v) - 1
    faces = []
    for k in range(len(rings) - 1):
        a, b = k * n, (k + 1) * n
        for i in range(n):
            j = (i + 1) % n
            faces += [[a + i, a + j, b + j], [a + i, b + j, b + i]]
    last = (len(rings) - 1) * n
    faces += [[last + i, last + (i + 1) % n, apex] for i in range(n)]
    faces += [[(i + 1) % n, i, base] for i in range(n)]
    return v, np.asarray(faces)


def building_solids(poly: Polygon, z_floor: float, z_eave: float, rise_mm: float,
                    shape: str, props: dict | None = None) -> list[Mesh]:
    """Solids for one building: walls from ``z_floor`` to ``z_eave`` and a roof rising
    ``rise_mm`` above the eave. Several solids may overlap (the caller unions them).

    Unknown or flat shapes and tiny rises get a flat top at ``z_eave + rise_mm / 2`` (the
    mean height of a pitched roof). A footprint with courtyards is roofed like any other:
    the courtyard edges are eaves (``_planes`` reads ``outline.boundary``); if that does not
    give closed solids it falls back to the same flat top.
    """
    props = props or {}
    shape = (shape or "flat").lower().strip()
    flat_top = z_eave + (rise_mm / 2 if shape != "flat" else rise_mm)
    if shape == "flat" or rise_mm <= 1e-6:
        m = prism(poly, z_floor, flat_top)
        return [m] if m is not None else []

    if shape in REVOLVED:
        label = polylabel(poly, tolerance=0.01)
        radius = poly.boundary.distance(label)
        body = prism(poly, z_floor, z_eave + 1e-3)
        out = [body] if body is not None else []
        if radius > 0.05:
            out.append(_revolved(np.array(label.coords[0]), radius, z_eave, rise_mm, shape))
        return out

    axis = _long_axis(poly)
    if str(props.get("roof:orientation") or "").lower() == "across":
        axis = np.array([-axis[1], axis[0]])
    # The roof reaches its full rise over the widest part of the footprint: the
    # radius of the largest inscribed circle is half the width of a rectangle and
    # of each arm of an L, where the bounding rectangle would overstate an L.
    half_width = poly.boundary.distance(polylabel(poly, tolerance=0.01))
    if shape not in HIPPED and poly.area >= 0.85 * poly.minimum_rotated_rectangle.area:
        # A gable spans the footprint across its ridge (half of it on each side),
        # whichever way the ridge runs.
        xy = np.asarray(poly.exterior.coords) @ np.array([-axis[1], axis[0]])
        half_width = np.ptp(xy) / 2
    slope = rise_mm / max(half_width, 1e-9)

    out: list[Mesh] = []
    pieces = convex_pieces(poly)
    for piece in pieces:
        if len(pieces) > 1:
            piece = _grow_across_cuts(piece, poly)
        if shape == "skillion":
            planes = _skillion_plane(piece, rise_mm, props.get("roof:direction"), axis)
            cap = rise_mm
        else:
            planes = _planes(piece, slope, None if shape in HIPPED else axis, poly)
            cap = rise_mm
        if not len(planes):
            m = prism(piece, z_floor, flat_top)
        else:
            top = _envelope_top(piece, planes, cap)
            m = None
            if top is not None:
                v, f = top
                v = v.copy()
                v[:, 2] += z_eave
                m = close_surface(v, f, lambda xy: np.full(len(xy), z_floor))
        if m is None:
            m = prism(piece, z_floor, flat_top)
        if m is not None:
            out.append(m)
    if poly.interiors and not all(_closed(m) for m in out):
        out = []
    if not out:
        m = prism(poly, z_floor, flat_top)
        out = [m] if m is not None else []
    return out


def _closed(mesh: Mesh) -> bool:
    """True when every edge of ``mesh`` is shared by exactly two faces, once in each direction."""
    f = np.asarray(mesh[1])
    if not len(f):
        return False
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    fwd = e[:, 0].astype(np.int64) * (int(e.max()) + 1) + e[:, 1]
    bwd = e[:, 1].astype(np.int64) * (int(e.max()) + 1) + e[:, 0]
    return len(np.unique(fwd)) == len(fwd) and np.array_equal(np.sort(fwd), np.sort(bwd))


def _skillion_plane(p: Polygon, rise_mm: float, direction, axis: np.ndarray) -> np.ndarray:
    """One plane falling toward ``roof:direction`` (compass degrees), from +rise to 0."""
    try:
        deg = float(str(direction).split()[0])
        down = np.array([math.sin(math.radians(deg)), math.cos(math.radians(deg))])
    except (TypeError, ValueError, IndexError):
        down = np.array([-axis[1], axis[0]])
    xy = np.asarray(p.exterior.coords)
    proj = xy @ down
    span = max(proj.max() - proj.min(), 1e-9)
    s = rise_mm / span
    # z = s * (proj.max() - x.down)
    return np.array([[-s * down[0], -s * down[1], s * proj.max()]])
