"""Per-layer polygons, solids, canopy and the viewer parts."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

import manifold3d as mf
import numpy as np
import shapely
import shapely.geometry
import trimesh
from numpy2stl.core.extrude import prism, prisms
from numpy2stl.processing.boolean import from_manifold, to_manifold, union
from shapely.geometry import Polygon

from city2stl.citymodel.geometry import (
    _is_flowing_water,
    _part_height_m,
    _roof,
    _roofed,
    _slab,
    _widths,
    assemble_parts,
    feature_polygons,
    merge_flat_roofs,
    split_on_ground,
)
from city2stl.citymodel.layers import RING_LAYERS, WALL_PIECE_MM, LayerStyle
from city2stl.citymodel.scale import (
    MIN_FOOTPRINT_MM2,
    PAD_LAYERS,
    SIMPLIFY_TOL_MM,
    SNAP_MM,
    TILED_UNION_MIN,
    TILED_UNION_TILE_MM,
    Mesh,
)
from city2stl.citymodel.terrain import Terrain
from city2stl.heights import min_height_from_tags
from city2stl.landmarks import LandmarkPlan

if TYPE_CHECKING:
    from city2stl.citymodel.on_terrain import CityModel

logger = logging.getLogger(__name__)

def _polygon_constants() -> dict:
    # wall_piece_mm is read by build_layer, not feature_polygons: it is here so
    # that the solid key (built on this one) changes with it.
    return {"simplify": SIMPLIFY_TOL_MM, "snap": SNAP_MM, "min_footprint": MIN_FOOTPRINT_MM2,
            "ring_layers": list(RING_LAYERS), "wall_piece_mm": WALL_PIECE_MM}


def _polygons_key(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                  features_digest: str | None = None) -> str:
    from city2stl import model_cache as mc

    return mc.polygons_key(name, features_digest or mc.digest(features), terrain.bbox,
                           terrain.scale, terrain.z.shape, style, _polygon_constants())


def layer_polygons(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                   cache: bool = True, features_digest: str | None = None
                   ) -> tuple[list[Polygon], list[dict], dict, str]:
    """:func:`feature_polygons` through the ``city_polygons`` disk cache.

    Returns (polygons, properties, counts, cache key). The key covers the
    features, bbox, scale, DEM shape and the style fields / constants the
    polygons depend on (``city2stl.model_cache.polygons_key``); ``cache=False``
    (or ``MAP2STL_CITY_CACHE=0``) computes without reading or writing.
    """
    from city2stl import model_cache as mc

    key = _polygons_key(name, features, style, terrain, features_digest)
    use = cache and mc.enabled()
    got = mc.read_polygons(key) if use else None
    if got is not None:
        return (*got, key)
    polys, props, counts = feature_polygons(name, features, style, terrain)
    if use:
        mc.write_polygons(key, polys, props, counts)
    return polys, props, counts, key


def layer_preflight(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                    tin_density: float = 0.0, cache: bool = True) -> dict:
    """Cheap per-layer figures for the pre-flight report, without building a solid.

    The same ``dropped`` / ``widened`` / ``clamped`` counts :func:`build_layer`
    reports (same polygons, same rules), plus ``thinnest_mm`` (narrowest printed
    footprint), ``tallest_mm`` (extruded top above the lowest ground under it),
    ``area_mm2``, ``volume_mm3`` (added, or removed for engraved / water),
    ``surface_mm2`` (extruded: roofs + walls) and
    ``faces_est``: 4 per outline vertex, plus the terrain vertices a draped slab
    carries (``tin_density`` = terrain vertices per mm²). The polygons come from
    the same disk cache the build uses (:func:`layer_polygons`).
    """
    polys, props, counts, _ = layer_polygons(name, features, style, terrain, cache)
    out: dict = {"mode": style.mode, "features": len(features), "polygons": len(polys), **counts}
    if not polys:
        return out
    arr = np.asarray(polys, dtype=object)
    area = shapely.area(arr)
    nverts = shapely.get_num_coordinates(arr)
    out["thinnest_mm"] = round(float(_widths(arr).min()), 3)
    if style.mode == "extrude":
        # Printed as drawn, not widened: the slicer may thin out or drop these.
        out["thin"] = int((_widths(arr) < style.min_width_mm).sum())
    out["area_mm2"] = round(float(area.sum()), 1)
    if style.mode == "extrude":
        polys, props, _, _ = assemble_parts(polys, props)
        arr = np.asarray(polys, dtype=object)
        z_per_m = terrain.scale.z_mm_per_m * style.height_scale
        base = np.array([min_height_from_tags(p) for p in props]) * z_per_m
        cap = _slender_cap(arr, props, style)
        height = np.array([float(p.get("height_m") or 10.0) for p in props]) * z_per_m
        out["clamped"] = int((height - base > cap).sum())
        if name in RING_LAYERS:   # as build_layer: ground-following pieces
            polys, owner = split_on_ground(polys)
            arr = np.asarray(polys, dtype=object)
            base, cap, height = base[owner], cap[owner], height[owner]
        lo, hi = terrain.ranges_under(polys)
        if name in PAD_LAYERS:
            hi = np.where(base > 0, hi, terrain.seats(polys, hi))
        # As in _roofed: never above base + cap, never thinner than min_height_mm.
        total = np.maximum(np.minimum(height, base + cap), style.min_height_mm)
        out["tallest_mm"] = round(float((hi - lo + total).max()), 2)
        # Above the ground: a part on a tower from base up, a building from its skirt.
        above = np.where(base > 0, total - base, total + (hi - lo) / 2)
        out["volume_mm3"] = round(float((shapely.area(arr) * above).sum()), 1)
        out["surface_mm2"] = round(float((shapely.area(arr) + shapely.length(arr) * above).sum()), 1)
        out["faces_est"] = int(4 * shapely.get_num_coordinates(arr).sum())
    else:
        sign = 1.0 if style.mode == "raised" else -1.0
        out["volume_mm3"] = round(sign * float(area.sum()) * style.offset_mm, 1)
        out["faces_est"] = int(4 * (nverts.sum() + tin_density * area.sum()))
    return out


def _slender_cap(arr, props, style) -> np.ndarray:
    """Per-feature height cap (mm above its base): ``max_slenderness`` x width, or no cap.

    Parts whose height came from a landmark override (``height_source == "landmark"``) are
    not capped: their heights are surveyed or published, and a buttress or turret is held up
    by the building it belongs to rather than standing alone.
    """
    if style.max_slenderness <= 0 or not len(arr):
        return np.full(len(arr), np.inf)
    cap = style.max_slenderness * _widths(arr)
    exempt = np.array([p.get("height_source") == "landmark" for p in props], bool)
    return np.where(exempt, np.inf, cap)


def build_layer(name: str, features: list[dict], style: LayerStyle,
                terrain: Terrain, landmarks: LandmarkPlan | None = None,
                polygons: tuple[list, list, dict] | None = None) -> tuple[list[Mesh], dict]:
    """Solids for one layer, plus counts for the report.

    ``landmarks`` (extrude layers): overridden buildings are swapped for their
    override solids before parts are assembled (``city2stl.landmarks``).
    ``polygons``: the layer's ``feature_polygons`` result, when the caller has it
    (e.g. from :func:`layer_polygons`' cache).
    Extrude layers merge flat roofs printing at the same layer
    (:func:`merge_flat_roofs`; ``merged_from`` / ``merged_into`` in the counts).
    ``RING_LAYERS`` (walls, fortifications) are extruded in ground-following
    pieces (:func:`split_on_ground`; ``pieces`` in the counts), each keeping its
    wall's height and slenderness cap.
    """
    polys, props, counts = polygons if polygons is not None else         feature_polygons(name, features, style, terrain)
    stats = {"features": len(features), "polygons": len(polys), **counts}
    solids: list[Mesh] = []
    if style.mode == "extrude":
        if landmarks:
            n_before = len(polys)
            polys, props, solids = landmarks.take(name, polys, props, terrain, style)
            if n_before != len(polys):
                stats["landmark_replaced"] = n_before - len(polys)
        polys, props, stats["parts"], stats["outlines_replaced"] = assemble_parts(polys, props)
        z_per_m = terrain.scale.z_mm_per_m * style.height_scale
        base = np.array([min_height_from_tags(p) for p in props]) * z_per_m
        cap = _slender_cap(np.asarray(polys, dtype=object), props, style)
        # The slenderness rule applies to each solid's own extent: a spire part
        # stands on its tower, not on the ground.
        want = np.array([float(p.get("height_m") or 10.0) for p in props]) * z_per_m - base
        stats["clamped"] = int((want > cap).sum())
        if name in RING_LAYERS:
            # Pieces keep the whole wall's cap: a sliver cut at a cell corner is
            # not a slender solid of its own.
            polys, owner = split_on_ground(polys)
            props, base, cap = [props[k] for k in owner], base[owner], cap[owner]
            stats["pieces"] = len(polys)
        lo, hi = terrain.ranges_under(polys)
        if name in PAD_LAYERS:
            # A padded building: top from its own lowest ground. A part on a tower keeps
            # the ground under it, which the tower's pad levelled.
            hi = np.where(base > 0, hi, terrain.seats(polys, hi))
        merged_solids, merged, mstats = merge_flat_roofs(
            polys, props, lo, hi, base, cap, z_per_m, style, terrain.rect)
        stats.update(mstats)
        solids.extend(merged_solids)
        # As _roofed: floor on the tower for a part, the skirt otherwise; flat
        # roofs as prisms in one vectorised pass, other roofs one by one.
        z_floor = np.where(base > 0, hi + base, np.maximum(lo - 0.2, 0.0))
        base_m = base / z_per_m if z_per_m > 0 else np.zeros(len(base))
        height = np.array([_part_height_m(float(p.get("height_m") or 10.0), float(b))
                           for p, b in zip(props, base_m, strict=True)])
        top = hi + np.maximum(np.minimum(height * z_per_m, base + cap), style.min_height_mm)
        rest = np.flatnonzero(~merged)
        flat = np.array([_roof(props[k], height[k], z_per_m, base_m[k])[0] == "flat"
                         for k in rest], bool)
        fk = rest[flat] if len(rest) else rest
        built = list(prisms(np.asarray(polys, dtype=object)[fk], z_floor[fk], top[fk]))
        solids.extend(m for m in built if m is not None)
        dropped_parts = sum(m is None for m in built)
        for k in (rest[~flat] if len(rest) else rest):
            got = _roofed(polys[k], props[k], z_floor[k], hi[k], z_per_m, style,
                          base[k] + cap[k], base[k])
            solids.extend(got)
            dropped_parts += not got
        if dropped_parts:
            stats["dropped"] = stats.get("dropped", 0) + dropped_parts
            logger.warning("layer %s: %d building(s) produced no solid", name, dropped_parts)
    elif style.mode == "water":
        # Standing water (lakes, reservoirs, the sea) is cut flat below its lowest
        # shore; flowing water follows the valley floor. Cut flat, a river on a
        # slope became a trench down to its lowest point along the whole course.
        lo, hi = terrain.ranges_under(polys)
        for poly, pr, l_, h_ in zip(polys, props, lo, hi, strict=True):
            if _is_flowing_water(pr):
                m = _slab(poly, terrain, 1.0, -style.offset_mm)
            else:
                m = prism(poly, max(l_ - style.offset_mm, 0.1), h_ + 1.0)
            if m is not None:
                solids.append(m)
    else:
        top, bottom = ((style.offset_mm, -1.0) if style.mode == "raised"
                       else (1.0, -style.offset_mm))
        if style.mode == "engraved" and style.depth_step_mm > 0:
            # Per-feature depth (vector rivers): one group per depth class, each cut
            # that deep. Classes overlap where a tributary meets its river; the
            # layer union keeps the deeper cut there.
            groups = depth_classes(props, style.depth_step_mm, style.offset_mm)
            stats["depth_classes_mm"] = sorted(groups)
        else:
            groups = {-bottom if style.mode == "engraved" else 0.0: list(range(len(polys)))}
        stats["slabs"] = 0
        for depth, idx in sorted(groups.items()):
            group = [polys[k] for k in idx]
            # One slab per connected area: overlapping or touching features (a road
            # network) would otherwise each carry walls and a bottom inside the others.
            if len(group) > 1:
                merged = shapely.set_precision(union_polygons(group), SNAP_MM)
                group = [p for p in shapely.get_parts(merged)
                         if p.geom_type == "Polygon" and p.area >= MIN_FOOTPRINT_MM2]
            stats["slabs"] += len(group)
            for poly in group:
                m = _slab(poly, terrain, top, bottom if style.mode == "raised" else -depth)
                if m is not None:
                    solids.append(m)
    stats["solids"] = len(solids)
    return solids, stats


def depth_classes(props: list[dict], step_mm: float, default_mm: float) -> dict[float, list[int]]:
    """{class depth (mm): feature indices}: each feature's ``depth_mm`` (else
    *default_mm*) rounded to a multiple of *step_mm*, never under one step."""
    groups: dict[float, list[int]] = {}
    for k, pr in enumerate(props):
        try:
            d = float(pr.get("depth_mm", default_mm))
        except (TypeError, ValueError):
            d = default_mm
        cls = round(max(round(d / step_mm), 1) * step_mm, 6)
        groups.setdefault(cls, []).append(k)
    return groups


def union_polygons(polys: Sequence[Polygon], tile_mm: float = TILED_UNION_TILE_MM,
                   workers: int = 4):
    """``shapely.union_all`` of *polys*, in threaded tiles above :data:`TILED_UNION_MIN`.

    Polygons are binned by centroid into *tile_mm* cells, each cell united on its
    own, then 2 x 2 blocks of cells merged level by level until one is left. GEOS
    releases the GIL, so the cells unite in parallel; the last merges are serial
    when the network is one connected blob, which caps the gain (31 s -> 21 s on
    100k synthetic reaches, 2026-10-17).
    """
    arr = np.asarray(polys, dtype=object)
    if len(arr) < TILED_UNION_MIN:
        return shapely.union_all(arr)
    from concurrent.futures import ThreadPoolExecutor

    c = shapely.get_coordinates(shapely.centroid(arr))
    ix = (c[:, 0] // tile_mm).astype(np.int64)
    iy = (c[:, 1] // tile_mm).astype(np.int64)
    # From 0: with negative cells, -1 // 2 == -1 never merges into cell 0 and the
    # level loop below would not end.
    ix -= ix.min()
    iy -= iy.min()
    cells: dict[tuple[int, int], list[int]] = {}
    for k, key in enumerate(zip(ix.tolist(), iy.tolist(), strict=True)):
        cells.setdefault(key, []).append(k)
    with ThreadPoolExecutor(workers) as ex:
        keys = list(cells)
        cur = dict(zip(keys, ex.map(shapely.union_all, [arr[cells[k]] for k in keys]),
                       strict=True))
        while len(cur) > 1:
            nxt: dict[tuple[int, int], list] = {}
            for (a, b), g in cur.items():
                nxt.setdefault((a // 2, b // 2), []).append(g)
            keys = list(nxt)
            cur = dict(zip(keys, ex.map(
                lambda gs: shapely.union_all(np.asarray(gs, dtype=object)),
                [nxt[k] for k in keys]), strict=True))
    return next(iter(cur.values()))


def _layer_solid(name: str, feats: list[dict], style: LayerStyle, terrain: Terrain,
                 plan: LandmarkPlan | None, terrain_digest: str, cache: bool
                 ) -> tuple[mf.Manifold | None, dict, str]:
    """One layer's union solid, report block and cache key (``city_solids`` cache).

    The key adds to the polygon key the whole style, the terrain heightfield and
    the landmark overrides the layer depends on: the overrides themselves for
    buildings, the footprints they replaced for later extrude layers (which drop
    features inside them), nothing otherwise. A buildings hit restores the
    plan's footprints and report, which later layers and the report read.
    """
    from city2stl import model_cache as mc

    t0 = time.perf_counter()
    fd = mc.digest(feats)
    pkey = _polygons_key(name, feats, style, terrain, fd)
    lm = None
    if plan and style.mode == "extrude":
        lm = (mc.overrides_digest(plan.overrides) if name == "buildings"
              else mc.footprints_digest(plan.footprints))
    key = mc.solid_key(pkey, style, terrain_digest, lm) if cache else ""
    hit = mc.read_mesh(mc.NS_SOLIDS, key) if cache else None
    if hit is not None:
        v, f, meta = hit
        if plan is not None and name == "buildings" and meta.get("landmarks"):
            plan.footprints.update({oid: shapely.from_wkb(w)
                                    for oid, w in meta["landmarks"]["footprints"].items()})
            plan.report.update(meta["landmarks"]["report"])
        u = to_manifold(v, f, strict=False) if len(f) else None
        rep = {**meta["report"], "cached": True,
               "seconds": {"geometry": 0.0, "union": round(time.perf_counter() - t0, 2)}}
        return u, rep, key
    polys = layer_polygons(name, feats, style, terrain, cache, fd)
    t1 = time.perf_counter()
    solids, stats = build_layer(name, feats, style, terrain, plan, polygons=polys[:3])
    t2 = time.perf_counter()
    u, rejected = union(solids)
    rep = {**stats, "rejected": rejected}
    if cache:
        meta = {"report": rep}
        if plan is not None and name == "buildings":
            meta["landmarks"] = {"footprints": {oid: shapely.to_wkb(fp, hex=True)
                                                for oid, fp in plan.footprints.items()},
                                 "report": plan.report}
        v, f = from_manifold(u) if u is not None else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))
        mc.write_mesh(mc.NS_SOLIDS, key, v, f, meta)
    rep = {**rep, "seconds": {"polygons": round(t1 - t0, 2), "geometry": round(t2 - t1, 2),
                              "union": round(time.perf_counter() - t2, 2)}}
    return u, rep, key


TREE_CLEAR_LAYERS = ("walls", "fortifications", "towers")   # canopy keeps clear of these


def _wall_keepout(layers_geojson: dict, styles: dict, terrain: Terrain, cache: bool):
    """The 2D zone (model mm) where canopy is removed: the footprints of the enabled
    ``TREE_CLEAR_LAYERS`` as printed (walls widened to the minimum width), grown by
    ``canopy.wall_clearance_mm``. None when no such layer is on the model."""
    from city2stl import canopy as cn

    polys: list = []
    for name in TREE_CLEAR_LAYERS:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or not feats:
            continue
        polys += layer_polygons(name, feats, style, terrain, cache)[0]
    if not polys:
        return None
    zone = shapely.buffer(union_polygons(polys), cn.wall_clearance_mm(terrain.mm_per_m))
    return None if zone.is_empty else zone


def _canopy_solid(canopy, terrain: Terrain, style: LayerStyle, terrain_digest: str,
                  cache: bool, clear=None) -> tuple[mf.Manifold | None, dict, str]:
    """The ``trees`` layer's union solid, report block and cache key (``city_solids`` cache).

    ``clear``: the keep-out from :func:`_wall_keepout`, cut from the canopy in 2D.
    """
    from city2stl import canopy as cn
    from city2stl import model_cache as mc

    clear_key = shapely.to_wkb(clear).hex() if clear is not None else ""
    key = (mc.digest(mc.MODEL_CACHE_VERSION, "trees", cn.CANOPY_VERSION, canopy.digest(),
                     terrain_digest, terrain.scale.mm_per_px, terrain.scale.z_mm_per_m,
                     terrain.bbox, style.enabled, clear_key) if cache else "")
    hit = mc.read_mesh(mc.NS_SOLIDS, key) if cache else None
    if hit is not None:
        v, f, meta = hit
        return (to_manifold(v, f, strict=False) if len(f) else None),             {**meta["report"], "cached": True}, key
    solids, stats = cn.canopy_solids(canopy, terrain, terrain.scale.z_mm_per_m, clear)
    u, rejected = union(solids)
    rep = {**stats, "rejected": rejected, "provider": canopy.provider, "preview": canopy.preview,
           "canopy_ha": canopy.stats.get("mask_ha")}
    if cache:
        v, f = from_manifold(u) if u is not None else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))
        mc.write_mesh(mc.NS_SOLIDS, key, v, f, {"report": rep})
    return u, rep, key


def _clear_canopy_under(u: mf.Manifold, key: str, feats: list[dict], style: LayerStyle,
                        terrain: Terrain, cache: bool) -> tuple[mf.Manifold, str]:
    """The canopy union ``u`` without the columns above a cut-in layer's footprints.

    A groove cut 0.6 mm into the ground only removes the first millimetre above it, so a
    crown 10 mm tall would overhang it. The footprints are extruded over the whole model
    height and subtracted from the canopy (the canopy mask itself is not touched).
    Returns (solid, cache key) -- the key covers the canopy key and the footprints.
    """
    from city2stl import model_cache as mc

    polys, _props, _counts, pkey = layer_polygons("trails", feats, style, terrain, cache)
    if not polys:
        return u, key
    ckey = mc.digest(mc.MODEL_CACHE_VERSION, "trees-clear", key, pkey) if cache else ""
    hit = mc.read_mesh(mc.NS_SOLIDS, ckey) if cache else None
    if hit is not None:
        v, f, _meta = hit
        return (to_manifold(v, f, strict=False) if len(f) else u), ckey
    merged = shapely.set_precision(union_polygons(polys), SNAP_MM)
    lo, hi = float(np.min(terrain.z)) - 1.0, float(np.max(terrain.z)) + 100.0
    cols = [prism(p, lo, hi) for p in shapely.get_parts(merged) if p.geom_type == "Polygon"]
    tall, _ = union([c for c in cols if c is not None])
    out = u - tall if tall is not None else u
    if cache:
        v, f = from_manifold(out)
        mc.write_mesh(mc.NS_SOLIDS, ckey, v, f, {"report": {}})
    return out, ckey


def viewer_parts(model: CityModel, pad_mm: float = 0.02) -> dict[str, trimesh.Trimesh]:
    """``model.parts`` for the Extrude viewer, with the cut-in regions split out of the terrain.

    Trails cut into the ground and water carved out of it have no solid of their own, so
    the Layers view would show them as terrain. The terrain faces whose centre lies in a
    cut footprint (the groove floor and walls) move to a part named ``trails`` / ``water``,
    which the viewer's palette, legend and switches already know. The printed STL / 3MF is
    unaffected: the face counts of the pieces add up to the terrain's.
    """
    parts = dict(model.parts)
    terr = parts.get("terrain")
    if terr is None or not model.cut_sources or not len(terr.faces):
        return parts
    v = np.asarray(terr.vertices, np.float64)
    f = np.asarray(terr.faces, np.int64)
    tri = v[f]
    cx, cy = tri[:, :, 0].mean(1), tri[:, :, 1].mean(1)
    # Side walls of the block (all three corners on one edge) and the underside are not groove.
    free = tri[:, :, 2].mean(1) > v[:, 2].min() + 1e-6
    for axis in (0, 1):
        lo_, hi_ = v[:, axis].min(), v[:, axis].max()
        free &= ~(np.all(np.abs(tri[:, :, axis] - lo_) < 1e-3, 1)
                  | np.all(np.abs(tri[:, :, axis] - hi_) < 1e-3, 1))
    nz = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 2]
    free &= nz > -1e-9
    taken = np.zeros(len(f), bool)
    pieces: dict[str, np.ndarray] = {}
    for group in ("trails", "water"):
        src = model.cut_sources.get(group)
        if src is None:
            continue
        polys = [p for p in src() if p is not None and not p.is_empty]
        if not polys:
            continue
        area = shapely.buffer(shapely.union_all(polys), pad_mm)
        sel = free & ~taken
        sel[sel] = shapely.contains_xy(area, cx[sel], cy[sel])
        if sel.any():
            pieces[group] = sel
            taken |= sel
    if not pieces:
        return parts

    def sub(mask: np.ndarray) -> trimesh.Trimesh:
        used, inv = np.unique(f[mask], return_inverse=True)
        return trimesh.Trimesh(v[used], inv.reshape(-1, 3), process=False)

    parts["terrain"] = sub(~taken)
    for group, sel in pieces.items():
        parts[group] = sub(sel)
    return parts
