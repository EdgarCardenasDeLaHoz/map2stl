"""Feature outlines: widths, polygons, roofs, triangulation, parts."""

from __future__ import annotations

import json
import logging
import math

import manifold3d as mf
import numpy as np
import shapely
import shapely.geometry
from numpy2stl.core.extrude import close_surface, orient_ccw, prism, prisms
from shapely.geometry import Polygon

from city2stl.citymodel.layers import (
    _WATERWAY_WIDTH_M,
    PISTE_LINE_WIDTH_M,
    RING_LAYERS,
    WALL_PIECE_MM,
    LayerStyle,
    is_downhill_piste,
)
from city2stl.citymodel.meshops import _manifold
from city2stl.citymodel.scale import (
    ENCLOSURE_TWIN_DIFF,
    MIN_FOOTPRINT_MM2,
    MIN_LEFTOVER_WIDTH_MM,
    OPEN_ENCLOSURE_MAX_INNER_SHARE,
    OPEN_ENCLOSURE_MIN_INNER,
    ROUND_QUAD_SEGS,
    SIMPLIFY_TOL_MM,
    SNAP_MM,
    Mesh,
)
from city2stl.citymodel.terrain import Terrain
from city2stl.roofs import building_solids

logger = logging.getLogger(__name__)

def _line_width_m(layer: str, props: dict, style: LayerStyle) -> float:
    for key in ("road_width_m", "width"):
        try:
            val = float(str(props.get(key)).split()[0])
            if val > 0:
                return val
        except (TypeError, ValueError, IndexError):
            pass
    if layer == "waterways":
        return _WATERWAY_WIDTH_M.get(str(props.get("waterway") or ""), style.line_width_m)
    if layer == "trails" and is_downhill_piste(props):
        return PISTE_LINE_WIDTH_M
    return style.line_width_m


def _widths(polys: np.ndarray) -> np.ndarray:
    """Footprint width: short side of the minimum rotated rectangle."""
    rect = shapely.minimum_rotated_rectangle(polys)
    c = shapely.get_coordinates(rect).reshape(len(polys), -1, 2)[:, :3]
    return np.minimum(np.linalg.norm(c[:, 1] - c[:, 0], axis=1),
                      np.linalg.norm(c[:, 2] - c[:, 1], axis=1))


def widen_thin(geoms: np.ndarray, min_width_mm: float) -> tuple[np.ndarray, int]:
    """Polygons narrower than *min_width_mm* grown to it (mitre buffer); (geoms, count)."""
    geoms = np.asarray(geoms, dtype=object)
    if not len(geoms):
        return geoms, 0
    w = _widths(geoms)
    thin = w < min_width_mm
    if thin.any():
        geoms = geoms.copy()
        geoms[thin] = shapely.buffer(geoms[thin], (min_width_mm - w[thin]) / 2, join_style="mitre")
    return geoms, int(thin.sum())


def _pinched(poly: Polygon) -> bool:
    """True if an interior ring touches the exterior or another interior ring."""
    rings = [shapely.LinearRing(r) for r in poly.interiors]
    shell = shapely.LinearRing(poly.exterior)
    return any(r.intersects(shell) for r in rings) or any(
        a.intersects(b) for i, a in enumerate(rings) for b in rings[i + 1:])


def _depinch(parts: np.ndarray, owner: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Open pinched holes of snapped polygons by one snap step (shrink, then grow).

    A hole touching its outline at one point is a valid polygon, but its prism
    shares that vertex between two walls (not manifold). Only pinched polygons are
    touched, and the buffer runs on the geometry without its precision grid and is
    re-snapped: on the grid itself a one-step negative buffer empties some valid
    holed polygons (Palacio de Carlos V, 403 mm2 -> 0). A result under 99% of the
    original area (or empty) is discarded and the original kept.
    """
    holed = np.flatnonzero(shapely.get_num_interior_rings(parts) > 0)
    changed = False
    for i in holed:
        if not _pinched(parts[i]):
            continue
        raw = shapely.set_precision(parts[i], 0)
        fixed = shapely.buffer(shapely.buffer(raw, -SNAP_MM, join_style="mitre"),
                               SNAP_MM, join_style="mitre")
        fixed = shapely.set_precision(fixed, SNAP_MM)
        if not shapely.is_empty(fixed) and shapely.area(fixed) >= 0.99 * shapely.area(parts[i]):
            parts[i] = fixed
            changed = True
    if changed:
        parts, sub = shapely.get_parts(parts, return_index=True)
        owner = owner[sub]
    return parts, owner


def feature_polygons(name: str, features: list[dict], style: LayerStyle,
                     terrain: Terrain) -> tuple[list[Polygon], list[dict], dict]:
    """Features as clipped, simplified, snapped model-mm polygons (vectorised).

    Lines are buffered by their width (:func:`_line_width_m`), flat caps and mitre
    joins unless ``style.round_lines`` (round, :data:`ROUND_QUAD_SEGS`). Polygons in
    ``RING_LAYERS`` (walls, fortifications) become their outline ring: every
    exterior and interior ring buffered by the same width, centred on the
    outline, so they print like a line wall drawn around the area (a polygon
    narrower than the width comes out filled). From there both follow the line
    path; :func:`build_layer` extrudes them in ground-following pieces
    (:func:`split_on_ground`).

    Features narrower than ``style.min_width_mm`` at model scale are widened to it
    (a 2 m trail at 1:3500 is 0.6 mm: below what a 0.4 mm nozzle lays down).
    Extruded footprints (buildings) are not, and none is dropped for its size: they
    print as drawn (user, 2026-10-02: widening grew 0.2 mm rowhouses 0.3 mm into the
    street, and lone sheds into blobs; the slicer prints what it can of a thin one).
    Polygons whose hole touches the outline (pinched) have it opened by one snap step
    (:func:`_depinch`); holed polygons that are not pinched are left alone.
    Returns (polygons, their properties, counts: ``dropped`` = features that
    produced nothing, ``widened``).
    """
    feats = [f for f in features if f.get("geometry")
             and not (name == "waterways" and (f.get("properties") or {}).get("natural") == "coastline")]
    counts = {"dropped": len(features) - len(feats), "widened": 0}
    if not feats:
        return [], [], counts
    props = [f.get("properties") or {} for f in feats]
    geoms = shapely.from_geojson([json.dumps(f["geometry"]) for f in feats], on_invalid="ignore")
    geoms = terrain.project(geoms)
    type_id = shapely.get_type_id(geoms)
    lines = (type_id == 1) | (type_id == 5)
    rings = ((type_id == 3) | (type_id == 6)) if name in RING_LAYERS else np.zeros_like(lines)
    if lines.any() or rings.any():
        banded = lines | rings
        width = terrain.m_to_mm([_line_width_m(name, props[i], style)
                                 for i in np.flatnonzero(banded)])
        counts["widened"] += int((width < style.min_width_mm).sum())
        half = np.maximum(width, style.min_width_mm) / 2
        is_line = lines[banded]
        if style.round_lines:
            geoms[lines] = shapely.buffer(geoms[lines], half[is_line], quad_segs=ROUND_QUAD_SEGS,
                                          cap_style="round", join_style="round")
        else:
            geoms[lines] = shapely.buffer(geoms[lines], half[is_line], cap_style="flat",
                                          join_style="mitre")
        if rings.any():
            # Outline band: the polygon grown by half the width minus it shrunk by
            # as much (mitre joins, as the lines; holes get their own band).
            area = shapely.make_valid(geoms[rings])
            h = half[~is_line]
            geoms[rings] = shapely.difference(shapely.buffer(area, h, join_style="mitre"),
                                              shapely.buffer(area, -h, join_style="mitre"))
    geoms = shapely.make_valid(geoms)
    areas = (~lines) & (shapely.get_type_id(geoms) >= 3) & ~shapely.is_empty(geoms)
    if areas.any() and style.mode != "extrude":
        idx = np.flatnonzero(areas)
        geoms[idx], n = widen_thin(geoms[idx], style.min_width_mm)
        counts["widened"] += n
    geoms = shapely.simplify(geoms, SIMPLIFY_TOL_MM, preserve_topology=True)
    geoms = shapely.intersection(geoms, terrain.rect)
    geoms = shapely.set_precision(geoms, SNAP_MM)
    parts, owner = shapely.get_parts(geoms, return_index=True)
    parts, owner = _depinch(parts, owner)
    # Extruded footprints print as drawn: only an empty one is dropped.
    min_area = 0.0 if style.mode == "extrude" else MIN_FOOTPRINT_MM2
    area = shapely.area(parts)
    polys_mask = (shapely.get_type_id(parts) == 3) & (area > 0) & (area >= min_area)
    out_polys = list(parts[polys_mask])
    out_props = [props[k] for k in owner[polys_mask]]
    produced = np.zeros(len(feats), bool)
    produced[owner[polys_mask]] = True
    counts["dropped"] += int((~produced).sum())
    return out_polys, out_props, counts


def _part_height_m(height_m: float, base_m: float) -> float:
    """Top (m above the ground) of a part whose own height is *height_m* above *base_m*.

    A ``height_m`` at or under the base was worked out from the ground (a default or a
    levels guess, e.g. 10 m for a part with ``min_height=20``): read it as the part's
    own extent, so the part gets a body instead of vanishing.
    """
    return height_m if height_m > base_m else base_m + height_m


def _roof(props: dict, height_m: float, z_per_m: float, base_m: float = 0.0
          ) -> tuple[str, float]:
    """(roof shape, roof height in mm) as built: a roof lower than 0.2 mm is flat.

    The default roof height and its cap follow the part's own extent (top - base).
    """
    shape_ = str(props.get("roof:shape") or "flat").lower().strip()
    if shape_ == "flat":
        return shape_, 0.0
    try:
        roof_m = float(str(props.get("roof:height")).split()[0])
    except (TypeError, ValueError, IndexError):
        roof_m = 0.3 * (height_m - base_m)
    roof_mm = min(max(roof_m, 0.0), 0.5 * (height_m - base_m)) * z_per_m
    if roof_mm <= 0.2:            # below print resolution: flat at full height
        return "flat", 0.0
    return shape_, roof_mm


def _roofed(poly: Polygon, props: dict, z_floor: float, ground_hi: float,
            z_per_m: float, style: LayerStyle, cap_mm: float = math.inf,
            base_mm: float = 0.0) -> list[Mesh]:
    """Solids for one building from the skirt floor to its roof (``city2stl.roofs``).

    OSM ``height`` includes the roof: the eave sits roof-height below the top.
    ``cap_mm`` limits the height above the ground (slenderness rule); ``base_mm`` is
    the part's base above the ground (the roof never reaches below it).
    """
    base_m = base_mm / z_per_m if z_per_m > 0 else 0.0
    height_m = _part_height_m(float(props.get("height_m") or 10.0), base_m)
    total = max(min(height_m * z_per_m, cap_mm), style.min_height_mm)
    shape_, roof_mm = _roof(props, height_m, z_per_m, base_m)
    roof_mm = min(roof_mm, max(total - base_mm, 0.0))
    top = ground_hi + total
    if shape_ == "flat":   # a prism (GEOS triangulation) is closed by construction
        m = prism(poly, z_floor, top)
        return [m] if m is not None else []
    try:
        solids = building_solids(poly, z_floor, top - roof_mm, roof_mm, shape_, props)
    except (RuntimeError, ValueError) as exc:   # Triangle on a sliver the snap left behind
        logger.debug("roof %s failed (%s); flat at mid-roof", shape_, exc)
        solids = []
    good = [m for m in solids if _manifold(m).status() == mf.Error.NoError]
    if len(good) == len(solids) and good:
        return good
    # Keep the building if a roof cannot be closed: flat at mid-roof height.
    m = prism(poly, z_floor, top - roof_mm / 2)
    return [m] if m is not None else []


def split_on_ground(polys: list[Polygon], cell_mm: float = WALL_PIECE_MM
                    ) -> tuple[list[Polygon], np.ndarray]:
    """Footprints cut by a ``cell_mm`` grid (origin 0, 0): (pieces, owner index).

    For ``RING_LAYERS``: extruded whole, a wall's top is the highest ground under
    the whole wall plus its height, so a wall running down a slope stands that
    slope's relief too tall at its foot (the Alhambra's outline ring: 52 m where
    it should be 12). Each piece is extruded on the ground under it instead, so the
    top steps with the terrain (at most ``cell_mm`` x the slope between pieces).
    Pieces of neighbouring footprints share the grid's cut lines.
    """
    if not polys:
        return [], np.zeros(0, np.int64)
    arr = np.asarray(polys, dtype=object)
    b = shapely.bounds(arr)
    i0 = np.floor(b[:, 0] / cell_mm).astype(np.int64)
    j0 = np.floor(b[:, 1] / cell_mm).astype(np.int64)
    ni = np.maximum(np.ceil(b[:, 2] / cell_mm).astype(np.int64) - i0, 1)
    nj = np.maximum(np.ceil(b[:, 3] / cell_mm).astype(np.int64) - j0, 1)
    cnt = ni * nj
    k = np.repeat(np.arange(len(arr)), cnt)
    r = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    ci, cj = i0[k] + r // nj[k], j0[k] + r % nj[k]
    cells = shapely.box(ci * cell_mm, cj * cell_mm, (ci + 1) * cell_mm, (cj + 1) * cell_mm)
    shapely.prepare(arr)
    hit = shapely.intersects(arr[k], cells)
    k, cells = k[hit], cells[hit]
    cut = shapely.make_valid(shapely.set_precision(shapely.intersection(arr[k], cells), SNAP_MM))
    parts, sub = shapely.get_parts(cut, return_index=True)
    ok = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 0)
    return list(parts[ok]), k[sub[ok]]


def merge_flat_roofs(polys: list[Polygon], props: list[dict], lo: np.ndarray, hi: np.ndarray,
                     base: np.ndarray, cap: np.ndarray, z_per_m: float, style: LayerStyle,
                     rect: Polygon) -> tuple[list[Mesh], np.ndarray, dict]:
    """Print-scale reduction: flat roofs that print at the same layer become one solid.

    Candidates are flat-roofed buildings standing on the ground (no
    ``building:part``, no ``min_height``; landmark overrides were already taken
    out). Their *absolute* top - highest ground under the footprint plus the
    height, after the min-height and slenderness rules - is rounded to
    ``style.layer_height_mm``: two tops in the same layer print as one surface.
    Candidates in the same layer that touch (or are closer than
    ``style.min_gap_mm``, 0 by default) form a group; each group is unioned,
    closed by half that gap (``buffer(+g/2).buffer(-g/2)``, mitre; skipped at 0),
    simplified at ``style.outline_tol_mm`` (skipped at 0), snapped and exploded,
    and every resulting polygon is one prism from the group's lowest skirt floor
    to its highest top (all within one layer).

    The slicer would draw the same outline, so this is lossless at print scale;
    what it saves is one solid (and its walls against its neighbours) per
    building. Hillside cities merge little (the ground under each building
    differs); flat ones merge whole blocks. Buildings in no group are left to
    the caller. Returns (solids, mask of the buildings merged, counts).
    """
    n = len(polys)
    counts = {"merged_from": 0, "merged_into": 0}
    merged = np.zeros(n, bool)
    if not style.merge_flat or n < 2:
        return [], merged, counts
    height_m = np.array([float(p.get("height_m") or 10.0) for p in props])
    flat = np.array([base[k] <= 0 and not is_part(props[k])
                     and _roof(props[k], height_m[k], z_per_m)[0] == "flat" for k in range(n)])
    idx = np.flatnonzero(flat)
    if len(idx) < 2:
        return [], merged, counts
    total = np.maximum(np.minimum(height_m[idx] * z_per_m, cap[idx]), style.min_height_mm)
    top = hi[idx] + total
    floor = np.maximum(lo[idx] - 0.2, 0.0)
    layer = np.round(top / max(style.layer_height_mm, 1e-6)).astype(np.int64)
    arr = np.asarray(polys, dtype=object)[idx]
    a, b = shapely.STRtree(arr).query(arr, predicate="dwithin", distance=style.min_gap_mm)
    same = (a < b) & (layer[a] == layer[b])
    if not same.any():
        return [], merged, counts
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = len(idx)
    _, comp = connected_components(coo_matrix((np.ones(same.sum()), (a[same], b[same])),
                                              shape=(m, m)), directed=False)
    size = np.bincount(comp)
    group_ids = np.flatnonzero(size > 1)
    r = style.min_gap_mm / 2
    unions = np.array([shapely.union_all(arr[comp == g]) for g in group_ids], dtype=object)
    closed = (shapely.buffer(shapely.buffer(unions, r, join_style="mitre"), -r, join_style="mitre")
              if r > 0 else unions)
    if style.outline_tol_mm > 0:
        closed = shapely.simplify(closed, style.outline_tol_mm, preserve_topology=True)
    # Mitre closing + simplify can leave a self-touching ring (Granada: GEOS "side
    # location conflict" in the intersection); make_valid may add stray lines, which
    # the polygon filter below drops.
    closed = shapely.make_valid(closed)
    closed = shapely.set_precision(shapely.intersection(closed, rect), SNAP_MM)
    parts, owner = shapely.get_parts(closed, return_index=True)
    parts, owner = _depinch(parts, owner)   # open pinched holes, as feature_polygons does
    # Any non-empty part prints, as feature_polygons keeps any footprint: a group of
    # sheds under MIN_FOOTPRINT_MM2 was dropped while its members counted as merged,
    # so they vanished from the print (2026-10-02).
    ok = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 0)
    parts, g = parts[ok], group_ids[owner[ok]]
    gfloor = np.full(comp.max() + 1, np.inf)
    gtop = np.full(comp.max() + 1, -np.inf)
    np.minimum.at(gfloor, comp, floor)
    np.maximum.at(gtop, comp, top)
    solids = [m for m in prisms(parts, gfloor[g], gtop[g]) if m is not None]
    in_group = np.isin(comp, group_ids)
    merged[idx[in_group]] = True
    counts["merged_from"] = int(in_group.sum())
    counts["merged_into"] = len(solids)
    return solids, merged, counts


def _slab(poly: Polygon, terrain: Terrain, top_off: float, bottom_off: float) -> Mesh | None:
    """Solid between terrain+bottom_off and terrain+top_off, following the terrain.

    The top is triangulated from the outline plus the adaptive terrain's own
    vertices inside it, so the slab carries exactly the detail the terrain needed
    (flat ground stays a few large triangles) instead of a fixed-density mesh.
    Outline edges are split at the terrain's seed spacing so they do not bridge
    over a crest between two distant outline vertices.
    """
    s = terrain.scale.mm_per_px
    poly = shapely.segmentize(poly, 4.0 * s)
    tri = triangulate_polygon(poly, terrain.tin_xy, 0.25 * s)
    if tri is None:
        return None
    v2, f = tri
    ground = terrain.sample(v2[:, 0], v2[:, 1])
    top = np.column_stack([v2, ground + top_off])
    f = orient_ccw(top, f)
    return close_surface(top, f, lambda xy: terrain.sample(xy[:, 0], xy[:, 1]) + bottom_off)


def triangulate_polygon(poly: Polygon, extra: np.ndarray | None = None,
                        inset: float = 0.0) -> tuple[np.ndarray, np.ndarray] | None:
    """Triangulation of ``poly`` whose edges include its outline and holes, plus the
    ``extra`` points (N, 2) lying more than ``inset`` inside it. Returns (xy, faces) or None.

    A constrained Delaunay triangulation built from robust pieces: qhull's
    Delaunay of all the points; then every outline segment that is not an edge
    of it is recovered by re-triangulating its cavity (the triangles it crosses,
    :func:`_recover_segments`) with GEOS's polygon triangulation. No point is
    added, so by Euler's formula the face count is that of any triangulation of
    these vertices (the one Triangle used to return included). Triangles whose
    centroid lies inside the polygon are kept.

    This replaced Shewchuk's Triangle ("p" switch), which on the near-degenerate
    segments snapped outlines produce can fail with "Topological inconsistency
    after splitting a segment", or not return at all.
    """
    from scipy.spatial import Delaunay, QhullError

    # The outline is noded first: a ring touching another at a vertex that lies
    # inside the other's segment (valid), or crossing it (invalid input), would
    # leave segments no triangulation can contain.
    lines = shapely.get_parts(shapely.node(shapely.boundary(poly)))
    coords, owner = shapely.get_coordinates(lines, return_index=True)
    k = np.flatnonzero(owner[1:] == owner[:-1])
    pts, segs = [coords], [np.column_stack([k, k + 1])]
    if extra is not None and len(extra):
        inner = shapely.buffer(poly, -inset) if inset > 0 else poly
        x0, y0, x1, y1 = poly.bounds
        t = np.asarray(extra, dtype=np.float64)
        cand = t[(t[:, 0] > x0) & (t[:, 0] < x1) & (t[:, 1] > y0) & (t[:, 1] < y1)]
        if len(cand) and not inner.is_empty:
            pts.append(cand[shapely.contains_xy(inner, cand[:, 0], cand[:, 1])])
    # Duplicate vertices (a snapped hole touching its outline) become one.
    verts, inv = np.unique(np.concatenate(pts), axis=0, return_inverse=True)
    seg = inv.ravel()[np.concatenate(segs)]
    seg = np.unique(np.sort(seg[seg[:, 0] != seg[:, 1]], axis=1), axis=0)
    if len(verts) < 3 or len(seg) < 3:
        return None
    try:
        simp = Delaunay(verts).simplices.astype(np.int64)
    except (QhullError, ValueError) as exc:
        logger.debug("triangulate failed: %s", exc)
        return None
    missing = ~_has_edges(simp, seg, len(verts))
    if missing.any():
        got = _recover_segments(verts, simp, seg, missing)
        if got is None:
            return None
        verts, simp = got
    c = verts[simp].mean(axis=1)
    f = _split_flat(verts, simp[shapely.contains_xy(poly, c[:, 0], c[:, 1])])
    if not len(f):
        return None
    used, f = np.unique(f, return_inverse=True)
    return verts[used], f.reshape(-1, 3)


def _has_edges(simp: np.ndarray, seg: np.ndarray, n: int) -> np.ndarray:
    """Per segment (sorted index pairs): is it an edge of the triangles ``simp``?"""
    simp, seg = np.asarray(simp, np.int64), np.asarray(seg, np.int64)   # qhull's are int32
    e = np.sort(np.concatenate([simp[:, [0, 1]], simp[:, [1, 2]], simp[:, [2, 0]]]), axis=1)
    return np.isin(seg[:, 0] * n + seg[:, 1], e[:, 0] * n + e[:, 1])


def _recover_segments(verts: np.ndarray, simp: np.ndarray, seg: np.ndarray,
                      missing: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Make every segment an edge: the triangles a missing segment crosses are
    removed, their union cut along all segments inside it (GEOS polygonize) and
    each cell triangulated with GEOS's constrained Delaunay. Cells only have
    existing vertices as corners (segments cross neither each other, after
    noding, nor any triangle edge outside the cavity), so no point is added.
    Returns (vertices, triangles), or None if a segment is still missing."""
    tri_polys = shapely.polygons(np.concatenate([verts[simp], verts[simp][:, :1]], axis=1))
    _, hit = shapely.STRtree(tri_polys).query(shapely.linestrings(verts[seg[missing]]),
                                              predicate="crosses")
    hit = np.unique(hit)
    # The cavity's outline from indices (edges used once by its triangles): a GEOS
    # union of the triangles would drop collinear outline vertices.
    n = len(verts)
    simp = np.asarray(simp, np.int64)
    e = np.sort(np.concatenate([simp[hit][:, [0, 1]], simp[hit][:, [1, 2]], simp[hit][:, [2, 0]]]), axis=1)
    ek, counts = np.unique(e[:, 0] * n + e[:, 1], return_counts=True)
    rim = np.column_stack(np.divmod(ek[counts == 1], n))
    # ... plus every segment inside it: the missing ones and those that are edges
    # of two cavity triangles.
    inner_seg = seg[missing | np.isin(seg[:, 0] * n + seg[:, 1], ek[counts == 2])]
    linework = shapely.union_all(shapely.linestrings(verts[np.vstack([rim, inner_seg])]))
    cells = shapely.get_parts(shapely.polygonize(shapely.get_parts(linework)))
    if len(cells):
        ci, _ = shapely.STRtree(tri_polys[hit]).query(shapely.point_on_surface(cells),
                                                      predicate="intersects")
        cells = cells[np.unique(ci)]
    tris = shapely.get_parts(shapely.constrained_delaunay_triangles(cells)) if len(cells) else []
    xy = shapely.get_coordinates(tris).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    # Corners are existing vertices, bit for bit; anything else (GEOS noded a
    # near-touch) becomes a new vertex.
    allv = np.vstack([verts, xy])
    uniq, first, inv = np.unique(allv, axis=0, return_index=True, return_inverse=True)
    inv = inv.ravel()
    remap = np.arange(len(allv))
    remap[len(verts):] = first[inv[len(verts):]]
    extra = remap[len(verts):] >= len(verts)
    if extra.any():
        logger.debug("triangulate: %d cavity corners are new vertices", int(extra.sum()))
    new = remap[len(verts):].reshape(-1, 3)
    keep = np.ones(len(simp), bool)
    keep[hit] = False
    out = np.vstack([simp[keep], new])
    if not _has_edges(out, seg, len(allv)).all():
        logger.debug("triangulate: %d outline segments not recovered", int((~_has_edges(out, seg, len(allv))).sum()))
        return None
    return allv, out


def _split_flat(xy: np.ndarray, f: np.ndarray, passes: int = 3) -> np.ndarray:
    """Remove zero-area triangles: qhull joins three collinear points of a split
    outline edge into one. For flat (a, b, c) with b between a and c, the
    triangle (a, c, d) across the long edge becomes (a, b, d) + (b, c, d) (a flip
    through b); with nobody across, the flat triangle is on the outline and is
    dropped (the outline runs a-c, straight through b's position)."""
    f = np.array(f, copy=True)
    for _ in range(passes):
        p = xy[f]
        d1, d2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
        cross = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
        scale = np.maximum(np.einsum("ij,ij->i", d1, d1), np.einsum("ij,ij->i", d2, d2))
        flat = np.flatnonzero(cross <= 1e-12 * np.maximum(scale, 1e-300))
        if not len(flat):
            return f
        drop = []
        for t in flat:
            tri = f[t]
            q = xy[tri]
            lens = [np.sum((q[(k + 1) % 3] - q[(k + 2) % 3]) ** 2) for k in range(3)]
            k = int(np.argmax(lens))                    # vertex opposite the long edge
            b, a, c = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
            other = np.flatnonzero((f == a).any(axis=1) & (f == c).any(axis=1))
            other = other[other != t]
            if len(other):
                s = other[0]
                dd = [v for v in f[s] if v != a and v != c][0]
                f[t] = [a, b, dd]
                f[s] = [b, c, dd]
            else:
                drop.append(t)
        f = np.delete(f, drop, axis=0)
    return f


def _is_flowing_water(props: dict) -> bool:
    """A river, stream or canal (line or riverbank area), not a lake or the sea."""
    if props.get("waterway"):
        return True
    return str(props.get("water") or "") in ("river", "stream", "canal", "stream_pool")


def is_part(props: dict) -> bool:
    """An OSM ``building:part`` (Simple 3D Buildings)."""
    v = props.get("building:part")
    return bool(v) and str(v).lower() not in ("no", "none", "nan")


def is_open_enclosure(poly, props: dict, inner) -> bool:
    """True for an enclosure that prints as a wall ring around a plaza, not a filled slab.

    ``poly`` is an outline whose tags make it a low-default enclosure
    (``heights.is_low_default_footprint``: a castle / fort / citywalls / courtyard
    outline, or a ruin), and ``inner`` the other footprints (buildings or
    ``building:part`` rows, same coordinate system). Those that count lie mostly (at
    least half of their own area) inside the outline and are not its twin (a copy of the
    outline itself, under :data:`ENCLOSURE_TWIN_DIFF` of its area apart, as the
    ``fortifications`` layer holds). Open means at least :data:`OPEN_ENCLOSURE_MIN_INNER`
    of them cover under :data:`OPEN_ENCLOSURE_MAX_INNER_SHARE` of the outline. An
    enclosure with nothing or little inside stays solid (Palacio de las Columnas); one
    more than half built over is a building. Granada Alcazaba: 9 towers on 23.5 % of
    4098 m2 and the rest a 3 m slab over what is a plaza.
    """
    from city2stl.heights import is_low_default_footprint

    if not is_low_default_footprint(props) or poly.area <= 0:
        return False
    inside = []
    for g in inner:
        part = g.intersection(poly)
        if part.area < 0.5 * g.area or g.symmetric_difference(poly).area < ENCLOSURE_TWIN_DIFF * poly.area:
            continue
        inside.append(part)
    if len(inside) < OPEN_ENCLOSURE_MIN_INNER:
        return False
    return shapely.union_all(inside).area < OPEN_ENCLOSURE_MAX_INNER_SHARE * poly.area


def assemble_parts(polys: list[Polygon], props: list[dict]) -> tuple[list, list, int, int]:
    """Simple 3D Buildings: where ``building:part`` features exist, they are the
    building; the outline (which carries the overall, usually tallest, height)
    only fills the area no part covers. Without this a cathedral printed as one
    block at the height of its bell tower. A leftover narrower than
    :data:`MIN_LEFTOVER_WIDTH_MM` (mean width) is dropped as a sliver, and the leftover
    of an open enclosure (:func:`is_open_enclosure`) is not printed at all.

    Returns (polygons, properties, number of parts, number of outlines trimmed).
    """
    part_idx = [k for k, pr in enumerate(props) if is_part(pr)]
    if not part_idx:
        return polys, props, 0, 0
    # Outlines whose interior overlaps a part (one vectorised query; merely
    # touching a part's wall is not overlapping), each trimmed by its own parts.
    arr = np.asarray(polys, dtype=object)
    part_arr = arr[part_idx]
    oi, pj = shapely.STRtree(part_arr).query(arr, predicate="intersects")
    is_part_k = np.zeros(len(polys), bool)
    is_part_k[part_idx] = True
    keep = ~is_part_k[oi]
    oi, pj = oi[keep], pj[keep]
    real = ~shapely.touches(arr[oi], part_arr[pj])
    oi, pj = oi[real], pj[real]
    # Each outline minus the union of its parts, all at once: the parts padded
    # into one row per outline, unioned along the row, then one difference.
    outl, first, cnt = np.unique(oi, return_index=True, return_counts=True)
    order = np.argsort(oi, kind="stable")
    grid = np.full((len(outl), int(cnt.max()) if len(cnt) else 0), None, dtype=object)
    slot = np.arange(len(oi)) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    grid[np.repeat(np.arange(len(outl)), cnt), slot] = part_arr[pj[order]]
    rest = shapely.set_precision(shapely.difference(arr[outl], shapely.union_all(grid, axis=1)),
                                 SNAP_MM)
    pieces, owner = shapely.get_parts(rest, return_index=True)
    area_p = shapely.area(pieces)
    with np.errstate(divide="ignore", invalid="ignore"):
        mean_width = 2.0 * area_p / shapely.length(pieces)
    good = ((shapely.get_type_id(pieces) == 3) & (area_p >= MIN_FOOTPRINT_MM2)
            & (mean_width >= MIN_LEFTOVER_WIDTH_MM))
    from city2stl.heights import is_low_default_footprint

    open_k = {k for k in outl.tolist() if is_low_default_footprint(props[k])
              and is_open_enclosure(arr[k], props[k], part_arr[pj[oi == k]])}
    by_outline: dict[int, list] = {}
    for g, o in zip(pieces[good], outl[owner[good]].tolist(), strict=True):
        if o not in open_k:
            by_outline.setdefault(o, []).append(g)
    trimmed_set = set(outl.tolist())
    out_p, out_pr = [], []
    for k, (poly, pr) in enumerate(zip(polys, props, strict=True)):
        if k not in trimmed_set:
            out_p.append(poly)
            out_pr.append(pr)
            continue
        for g in by_outline.get(k, []):
            out_p.append(g)
            out_pr.append(pr)
    trimmed = len(trimmed_set)
    return out_p, out_pr, len(part_idx), trimmed
