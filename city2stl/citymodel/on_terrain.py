"""CityModel and the end-to-end build on a terrain."""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import manifold3d as mf
import numpy as np
import shapely
import shapely.geometry
import trimesh
from shapely.geometry import Polygon

from city2stl import model_cache as mc
from city2stl.citymodel.build import (
    _canopy_solid,
    _clear_canopy_under,
    _layer_solid,
    _wall_keepout,
    layer_polygons,
)
from city2stl.citymodel.geometry import assemble_parts, is_open_enclosure
from city2stl.citymodel.layers import LAYER_PRIORITY, LayerStyle, resolve_layers
from city2stl.citymodel.meshops import _manifold, _to_trimesh, lossless_simplify, welded_watertight
from city2stl.citymodel.scale import (
    MIN_FOOTPRINT_MM2,
    PAD_LAYERS,
    PAD_MAX_DROP_MM,
    SIMPLIFY_TOL_MM,
    SNAP_MM,
    SOURCE_VERTICAL_STEP_M,
    TERRAIN_MAX_ERROR_MM,
    ModelScale,
    choose_scale,
)
from city2stl.citymodel.terrain import Terrain, prepare_dem, terrain_solid
from city2stl.citymodel.trails import filter_trails
from city2stl.heights import is_low_default_footprint, min_height_from_tags
from city2stl.landmarks import REPLACE_OVERLAP, LandmarkPlan
from geo2stl.geo import bbox_diagonal_km
from geo2stl.perf import perf_step

logger = logging.getLogger(__name__)

@dataclass
class CityModel:
    merged: trimesh.Trimesh
    parts: dict[str, trimesh.Trimesh]
    scale: ModelScale
    report: dict
    # Viewer only: {"trails" | "water": zero-argument callable -> the footprints (mm) of the
    # layers cut into the terrain}; see :func:`viewer_parts`.
    cut_sources: dict = field(default_factory=dict)


def build_city_model(
    dem_m: np.ndarray,
    bbox: dict,
    layers_geojson: dict[str, dict],
    *,
    mm_per_px: float = 1.0,
    z_mode: Literal["auto", "true", "fit"] = "auto",
    exaggeration: float = 1.0,
    fit_height_mm: float = 30.0,
    base_mm: float = 5.0,
    median_size: int = 3,
    terrain_max_error_mm: float | None = None,
    simplify: bool = True,
    layer_overrides: dict | None = None,
    landmark_overrides: dict | None = None,
    cache: bool = True,
    trail_context: dict | None = None,
    canopy=None,
    level_ground: bool = False,
) -> CityModel:
    """Terrain from ``dem_m`` (metres, row 0 north, already projected like the
    app's DEM) plus the OSM layers in ``layers_geojson`` ({layer: FeatureCollection}).

    Convenience for callers holding a plain DEM: the terrain stage here is only the
    median filter and the scale. The app runs its own terrain stage (composite,
    edits, sea-level cap, label, contours) and calls :func:`build_on_terrain`.
    """
    dem = prepare_dem(dem_m, median_size)
    scale = choose_scale(bbox, dem.shape, float(dem.min()), float(dem.max()),
                         mm_per_px=mm_per_px, z_mode=z_mode, exaggeration=exaggeration,
                         fit_height_mm=fit_height_mm, base_mm=base_mm)
    return build_on_terrain(scale.z_mm(dem), bbox, scale, layers_geojson,
                            terrain_max_error_mm=terrain_max_error_mm, simplify=simplify,
                            layer_overrides=layer_overrides,
                            landmark_overrides=landmark_overrides, cache=cache,
                            trail_context=trail_context, canopy=canopy,
                            level_ground=level_ground)


#: Layers whose OSM query also returns features the buildings layer already has
#: (a cathedral is ``building=cathedral`` and ``amenity=place_of_worship``).
BUILDING_COPY_LAYERS = ("churches", "towers", "fortifications")


def _polygons(feats: list[dict]) -> tuple[list[int], np.ndarray]:
    """Indices and valid shapely geometries of the polygonal features (others skipped)."""
    idx, geoms = [], []
    for i, f in enumerate(feats):
        g = (f or {}).get("geometry") or {}
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        try:
            geoms.append(shapely.geometry.shape(g))
        except (ValueError, TypeError, AttributeError):
            continue
        idx.append(i)
    arr = shapely.make_valid(np.asarray(geoms, dtype=object)) if geoms else np.empty(0, object)
    keep = ~shapely.is_empty(arr) & (shapely.area(arr) > 0) if len(arr) else np.zeros(0, bool)
    return [i for i, k in zip(idx, keep, strict=True) if k], arr[keep]


def building_cover(building_feats: list[dict]) -> shapely.STRtree | None:
    """Spatial index of the buildings layer's footprints for :func:`drop_building_copies`."""
    _, geoms = _polygons(building_feats)
    return shapely.STRtree(geoms) if len(geoms) else None


def drop_building_copies(feats: list[dict], cover: shapely.STRtree | None) -> tuple[list[dict], int]:
    """Drop the polygons in ``feats`` that lie at least ``REPLACE_OVERLAP`` inside buildings.

    The ``churches``, ``towers`` and ``fortifications`` queries return the same
    outlines the buildings layer has, but with only a name and no ``building:part``
    data. Extruded on their own they become one flat block at the outline's height
    that swallows the building's parts (Granada Cathedral: a 45 m slab over 41
    parts of 16.5 to 50 m). The buildings layer draws those footprints properly,
    so these layers keep only what it lacks. Lines and points are kept. An open
    enclosure (:func:`is_open_enclosure`: Alcazaba, a plaza with towers on under half
    of it) is kept too: its fortifications copy prints as the wall ring while
    ``assemble_parts`` leaves the plaza unfilled. Same rule
    as ``city2stl.landmarks.LandmarkPlan.take``. ``cover`` comes from
    :func:`building_cover`. Returns the kept features and how many were dropped.
    """

    if cover is None or not feats:
        return feats, 0
    idx, geoms = _polygons(feats)
    drop = set()
    for i, g in zip(idx, geoms, strict=True):
        hits = cover.query(g, predicate="intersects")
        if not len(hits):
            continue
        props = (feats[i] or {}).get("properties") or {}
        if (is_low_default_footprint(props)
                and is_open_enclosure(g, props, cover.geometries[hits])):
            continue   # kept: RING_LAYERS draws its wall ring; the buildings layer prints no slab
        try:
            inside = shapely.area(shapely.intersection(g, shapely.union_all(cover.geometries[hits])))
        except shapely.errors.GEOSException:
            continue
        if inside >= REPLACE_OVERLAP * g.area:
            drop.add(i)
    return [f for i, f in enumerate(feats) if i not in drop], len(drop)


# Level ground under buildings (F-PLINTH). Each building on a slope gets a level pad at
# the lowest ground under its footprint: the terrain heightfield is cut down there before
# anything is built on it, and build_layer seats the building on that level
# (Terrain.seats), so the top is pad + height and the wall is the true height on every
# side. Draped layers (roads, green) sample the same terrace. Pads are per building: in a
# hill town's touching rows a shared pad at the block's lowest level sank most houses
# past the cap, and they fell back to the highest-ground seating (Albaicín, 2026-12-23).


def _patch_corner_cells(terrain: Terrain, polys: Sequence[Polygon]
                        ) -> tuple[np.ndarray, np.ndarray]:
    """(polygon index, flat DEM index) of every DEM cell that is a corner of a bilinear
    patch (the square between four cell centres) touching the polygon: exactly the cells
    :meth:`Terrain.sample` mixes anywhere inside it. Flatten these and the ground is
    level under the whole footprint, vertices and cell centres alike."""
    h, w = terrain.z.shape
    s = terrain.scale.mm_per_px
    arr = np.asarray(polys, dtype=object)
    b = shapely.bounds(arr)
    ok = np.isfinite(b).all(axis=1)
    b = np.where(ok[:, None], b, 0.0)
    j0 = np.clip(np.floor(b[:, 0] / s), 0, w - 2).astype(np.int64)
    j1 = np.clip(np.floor(b[:, 2] / s), 0, w - 2).astype(np.int64)
    i0 = np.clip(np.floor((h - 1) - b[:, 3] / s), 0, h - 2).astype(np.int64)
    i1 = np.clip(np.floor((h - 1) - b[:, 1] / s), 0, h - 2).astype(np.int64)
    nj = np.where(ok, j1 - j0 + 1, 0)
    ni = np.where(ok, i1 - i0 + 1, 0)
    cnt = nj * ni
    total = int(cnt.sum())
    if not total:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    k = np.repeat(np.arange(len(arr), dtype=np.int64), cnt)   # int64: k * (h * w) overflows int32
    r = np.arange(total, dtype=np.int64) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    pi = i0[k] + r // nj[k]
    pj = j0[k] + r % nj[k]
    patch = shapely.box(pj * s, (h - 2 - pi) * s, (pj + 1) * s, (h - 1 - pi) * s)
    shapely.prepare(arr)
    hit = shapely.intersects(arr[k], patch)
    k, pi, pj = k[hit], pi[hit], pj[hit]
    kk = np.concatenate([k, k, k, k])
    cells = np.concatenate([pi * w + pj, (pi + 1) * w + pj, pi * w + pj + 1, (pi + 1) * w + pj + 1])
    pair = np.unique(kk * (h * w) + cells)
    return pair // (h * w), pair % (h * w)


def level_pads(terrain: Terrain, polys: Sequence[Polygon], min_drop_mm: float,
               max_drop_mm: float = PAD_MAX_DROP_MM) -> tuple[np.ndarray, dict]:
    """The terrain heightfield with a level pad under every building that needs one.

    A building needs a pad when the ground under its footprint drops by at least
    ``min_drop_mm`` (one print layer) and at most ``max_drop_mm``; the pad level is the
    lowest ground under it. A DEM cell under two pads takes the lower level, so no pad
    rises above its building's level anywhere under the footprint; the building's top
    comes from that level (:meth:`Terrain.seats`), not from the terrain after padding,
    which a lower neighbour may have cut into. Returns (new z, counts).
    """
    n = len(polys)
    z = terrain.z.copy()
    stats = {"candidates": 0, "pads": 0, "capped": 0, "mean_drop_mm": 0.0, "max_drop_mm": 0.0}
    if not n:
        return z, stats
    lo, hi = terrain.ranges_under(polys)
    drop = hi - lo
    cand = np.isfinite(drop) & (drop >= min_drop_mm)
    sel = cand & (drop <= max_drop_mm)
    stats.update(candidates=int(cand.sum()), capped=int(cand.sum() - sel.sum()))
    if not sel.any():
        return z, stats
    idx = np.flatnonzero(sel)
    k, cell = _patch_corner_cells(terrain, np.asarray(polys, dtype=object)[idx])
    level = np.full(z.size, np.inf)
    np.minimum.at(level, cell, lo[idx[k]])
    z.ravel()[cell] = level[cell]
    stats.update(pads=int(sel.sum()), mean_drop_mm=round(float(drop[sel].mean()), 3),
                 max_drop_mm=round(float(drop[sel].max()), 3))
    return z, stats


def _pad_polygons(terrain: Terrain, layers_geojson: dict, styles: dict[str, LayerStyle],
                  skip_ids: set[str], cache: bool) -> list[Polygon]:
    """Footprints of the pad layers as ``build_layer`` extrudes them (parts standing on a
    tower and landmark-replaced buildings excluded)."""
    out: list[Polygon] = []
    for name in PAD_LAYERS:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or style.mode != "extrude" or not feats:
            continue
        polys, props, _, _ = layer_polygons(name, feats, style, terrain, cache)
        polys, props, _, _ = assemble_parts(polys, props)
        out.extend(p for p, pr in zip(polys, props, strict=True)
                   if min_height_from_tags(pr) <= 0 and str(pr.get("osm_id") or "") not in skip_ids)
    return out


def build_on_terrain(
    z_mm: np.ndarray,
    bbox: dict | None,
    scale: ModelScale,
    layers_geojson: dict[str, dict],
    *,
    terrain_max_error_mm: float | None = None,
    simplify: bool = True,
    layer_overrides: dict | None = None,
    landmark_overrides: dict | None = None,
    cache: bool = True,
    trail_context: dict | None = None,
    canopy=None,
    level_ground: bool = False,
    progress=None,
) -> CityModel:
    """The feature stage: OSM layers on a finished terrain heightfield.

    ``z_mm`` is the terrain top surface in model mm (row 0 north, base included),
    as produced by the terrain stage with ``scale``. With no layers this is the
    terrain-only model every mesh export uses. ``bbox`` is needed only to place
    features.

    ``level_ground`` (F-PLINTH): flatten the terrain under every building that stands
    on a slope to a pad at its lowest ground (:func:`level_pads`), so the building top is
    pad + height. False (default here; the city export defaults to True): the old seating,
    top from the highest ground with a buried skirt. The report's ``level_ground`` block
    counts the pads.

    ``landmark_overrides``: ``{osm_id: LandmarkOverride}`` from
    ``city2stl.landmarks.resolve_overrides`` -- those buildings are replaced by an
    uploaded mesh or a surveyed nDSM solid; the report's ``landmarks`` block says
    which were applied and why any was not.

    ``progress(fraction, message)`` (optional): called with 0..1 before the terrain, each
    layer's solid, the assembly and the simplification. It may raise to stop the build
    (the city task raises ``FetchCancelled`` when its job was cancelled), so a cancel
    takes effect between layers.

    ``cache``: the terrain solid, each layer's polygons and each layer's union
    solid are read from / written to the disk caches of ``city2stl.model_cache``
    (keyed by digests of everything they depend on), so a rebuild with unchanged
    inputs skips all layer geometry and changing one input rebuilds only what it
    touches. Each layer's report says ``"cached": true`` when it was a hit.
    Disabled by ``cache=False`` or ``MAP2STL_CITY_CACHE=0``.

    Trails (when enabled) are first cut to hiking trails outside town
    (:func:`filter_trails`) using the buildings and roads in ``layers_geojson``,
    else in ``trail_context`` ({layer: FeatureCollection}: layers that are not
    built but still say where the town is); the trails report carries
    ``trails_kept`` / ``trails_dropped``.
    """

    def _step(frac: float, message: str) -> None:
        if progress is not None:
            progress(min(max(frac, 0.0), 1.0), message)

    _step(0.0, "Building terrain...")
    cache = cache and mc.enabled()
    dem_shape = z_mm.shape
    terrain = Terrain(np.asarray(z_mm, np.float64), bbox or {}, scale)
    if terrain_max_error_mm is None:
        terrain_max_error_mm = max(TERRAIN_MAX_ERROR_MM,
                                   0.5 * SOURCE_VERTICAL_STEP_M * scale.z_mm_per_m)
    t0 = time.perf_counter()
    styles = resolve_layers(layer_overrides)
    pad_stats = None
    if level_ground and bbox:
        pad_polys = _pad_polygons(terrain, layers_geojson, styles,
                                  {str(k) for k in (landmark_overrides or {})}, cache)
        layer_h = max((styles[n].layer_height_mm for n in PAD_LAYERS if n in styles), default=0.1)
        z_pad, pad_stats = level_pads(terrain, pad_polys, layer_h)
        logger.info("level_ground: %d footprints, %s", len(pad_polys), pad_stats)
        if pad_stats["pads"]:
            terrain = Terrain(z_pad, terrain.bbox, scale, unpadded=terrain.z, pad_min_mm=layer_h)
    ground = terrain_solid(terrain, terrain_max_error_mm, cache=cache)
    timings = {"terrain": round(time.perf_counter() - t0, 2)}
    ground_m = _manifold(ground)

    report: dict = {"scale": scale.describe(), "dem_shape": list(dem_shape),
                    "diagonal_km": round(bbox_diagonal_km(bbox), 2) if bbox else None,
                    "tolerances_mm": {"terrain": terrain_max_error_mm, "outline": SIMPLIFY_TOL_MM,
                                      "snap": SNAP_MM, "min_footprint_mm2": MIN_FOOTPRINT_MM2},
                    # full-resolution grid solid (top + bottom) vs the adaptive one
                    "terrain_faces": {"grid": 4 * (dem_shape[0] - 1) * (dem_shape[1] - 1),
                                      "adaptive": int(len(ground[1]))},
                    "layers": {}}
    if pad_stats is not None:
        report["level_ground"] = pad_stats

    terrain_digest = mc.digest(terrain.z) if cache else ""
    trail_stats = None
    tstyle = styles.get("trails")
    tfeats = (layers_geojson.get("trails") or {}).get("features") or []
    if tstyle is not None and tstyle.enabled and tfeats and bbox:
        ctx = {**(trail_context or {}), **layers_geojson}
        kept, trail_stats = filter_trails(
            tfeats, terrain, (ctx.get("buildings") or {}).get("features"),
            (ctx.get("roads") or {}).get("features"))
        layers_geojson = {**layers_geojson, "trails": {"type": "FeatureCollection", "features": kept}}
    adds: dict[str, mf.Manifold] = {}
    cuts: dict[str, mf.Manifold] = {}
    cut_layers: dict[str, tuple[list[dict], LayerStyle]] = {}
    layer_keys: dict[str, str] = {}
    plan = LandmarkPlan(landmark_overrides) if landmark_overrides else None
    building_feats = (layers_geojson.get("buildings") or {}).get("features") or []
    buildings_on = bool(building_feats) and getattr(styles.get("buildings"), "enabled", False)
    cover = None  # built on first use: indexing a city's footprints takes seconds
    # Steps for the progress callback: the layers to build, the canopy, assembly, simplify.
    n_layers = sum(1 for n in styles if styles[n].enabled and (layers_geojson.get(n) or {}).get("features"))
    n_steps = n_layers + (1 if canopy else 0) + 2
    done_steps = 0
    for name in LAYER_PRIORITY + [n for n in styles if n not in LAYER_PRIORITY]:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or not feats:
            continue
        if not bbox:
            raise ValueError(f"layer {name!r} needs the model's bbox to place its features")
        copies = 0
        if name in BUILDING_COPY_LAYERS and buildings_on:
            if cover is None:
                cover = building_cover(building_feats)
            feats, copies = drop_building_copies(feats, cover)
            if not feats:
                report["layers"][name] = {"mode": style.mode, "building_copies_dropped": copies}
                continue
        _step(0.05 + 0.85 * done_steps / n_steps, f"Building {name}...")
        done_steps += 1
        t0 = time.perf_counter()
        u, rep, layer_keys[name] = _layer_solid(name, feats, style, terrain, plan,
                                                terrain_digest, cache)
        rep["seconds"]["total"] = round(time.perf_counter() - t0, 2)
        report["layers"][name] = {"mode": style.mode, **rep}
        if copies:
            report["layers"][name]["building_copies_dropped"] = copies
        if name == "trails" and trail_stats:
            report["layers"][name].update(trail_stats)
        if u is not None:
            (cuts if style.mode in ("engraved", "water") else adds)[name] = u
        if style.mode in ("engraved", "water"):
            cut_layers[name] = (feats, style)
    tstyle = styles.get("trees")
    if canopy and tstyle is not None and tstyle.enabled and bbox:
        _step(0.05 + 0.85 * done_steps / n_steps, "Building trees...")
        done_steps += 1
        t0 = time.perf_counter()
        u, rep, layer_keys["trees"] = _canopy_solid(
            canopy, terrain, tstyle, terrain_digest, cache,
            _wall_keepout(layers_geojson, styles, terrain, cache))
        rep["seconds"] = {"total": round(time.perf_counter() - t0, 2)}
        report["layers"]["trees"] = {"mode": tstyle.mode, **rep}
        if u is not None and "trails" in cut_layers:
            u, layer_keys["trees"] = _clear_canopy_under(
                u, layer_keys["trees"], *cut_layers["trails"], terrain, cache)
        if u is not None:
            adds["trees"] = u
    elif canopy is not None and not canopy and getattr(canopy, "reason", ""):
        report["layers"]["trees"] = {"mode": "canopy", "off": canopy.reason}
    if plan is not None:
        report["landmarks"] = plan.report

    sources = {}
    for lname, (lfeats, lstyle) in cut_layers.items():
        group = "trails" if lname == "trails" else "water"
        sources.setdefault(group, []).append(
            lambda lname=lname, lfeats=lfeats, lstyle=lstyle:
                layer_polygons(lname, lfeats, lstyle, terrain, cache)[0])
    sources = {g: (lambda fs=fs: [p for f in fs for p in f()]) for g, fs in sources.items()}

    # The whole model: with every input unchanged, assembly and the lossless
    # simplification (most of a rebuild) are skipped too.
    model_key = (mc.digest(mc.MODEL_CACHE_VERSION, "model", terrain_digest, terrain_max_error_mm,
                           scale.mm_per_px, sorted(layer_keys.items()), bool(simplify), bool(level_ground))
                 if cache else "")
    got = _read_model(model_key) if cache else None
    if got is not None:
        merged, parts, cached_rep = got
        report.update(cached_rep)
        report["model_cached"] = True
        timings["assemble"] = 0.0
        report["seconds"] = timings
        return CityModel(merged, parts, scale, report, sources)

    _step(0.05 + 0.85 * done_steps / n_steps, "Assembling the model...")
    t0 = time.perf_counter()
    with perf_step("assemble", layers=len(adds)):
        merged, parts = assemble_model(ground_m, adds, cuts)
    timings["assemble"] = round(time.perf_counter() - t0, 2)
    t0 = time.perf_counter()
    if simplify:
        _step(0.05 + 0.85 * (done_steps + 1) / n_steps, "Simplifying the model...")
        before = len(merged.faces)
        # The merged model and every part are simplified separately (shared surfaces
        # simplify differently on each side, so merged cannot be rebuilt from the
        # parts). They are independent and mostly GEOS / numpy work that releases the
        # GIL: 4 threads, largest first, took Granada from 22 s to 10 s.
        from concurrent.futures import ThreadPoolExecutor

        jobs = {"__merged__": merged, **parts}
        order = sorted(jobs, key=lambda k: -len(jobs[k].faces))
        with ThreadPoolExecutor(max_workers=4) as ex:
            done = dict(zip(order, ex.map(lambda k: lossless_simplify(jobs[k]), order), strict=True))
        merged = done.pop("__merged__")
        parts = {k: done[k] for k in parts}
        report["lossless_simplify"] = {"faces_before": before, "faces_after": len(merged.faces)}
        timings["simplify"] = round(time.perf_counter() - t0, 2)
    report["seconds"] = timings

    report["merged"] = {"faces": len(merged.faces), "watertight": welded_watertight(merged),
                        "volume_mm3": round(float(merged.volume), 1),
                        "size_mm": [round(float(x), 2) for x in merged.extents]}
    report["parts"] = {k: len(v.faces) for k, v in parts.items()}
    if cache:
        _write_model(model_key, merged, parts,
                     {k: report[k] for k in ("merged", "parts", "lossless_simplify") if k in report})
    return CityModel(merged, parts, scale, report, sources)


def assemble_model(ground_m: mf.Manifold, adds: dict[str, mf.Manifold],
                   cuts: dict[str, mf.Manifold]
                   ) -> tuple[trimesh.Trimesh, dict[str, trimesh.Trimesh]]:
    """The merged solid and the disjoint 3MF parts from the terrain and layer solids.

    ``adds`` (raised / extruded layers) in priority order: each part is its layer
    minus the terrain and every earlier layer, and minus every cut (engraved /
    water layers). The merged solid is the union of everything minus the cuts.
    """
    cut_all = mf.Manifold.batch_boolean(list(cuts.values()), mf.OpType.Add) if cuts else None
    ground_cut = ground_m - cut_all if cut_all is not None else ground_m

    parts: dict[str, trimesh.Trimesh] = {"terrain": _to_trimesh(ground_cut)}
    # Sequential on purpose (2026-09-29, Granada): one batch union of all layers
    # (5 s), per-part subtraction chains without the growing union (34 s), threads
    # (no gain: manifold3d holds the GIL) and batching small layers were all slower.
    claimed = ground_m
    for name, m in adds.items():
        own = m - claimed
        if cut_all is not None:
            own = own - cut_all
        if not own.is_empty():
            parts[name] = _to_trimesh(own)
        claimed = claimed + m
    merged = _to_trimesh(claimed - cut_all if cut_all is not None else claimed)
    return merged, parts


def _read_model(key: str) -> tuple[trimesh.Trimesh, dict, dict] | None:
    """(merged, parts, report fields) from the ``city_models`` cache, or None."""
    from geo2stl.cache import read_array_cache  # lazy: patched geo2stl.cache.read_array_cache

    got = read_array_cache("city_models", key)
    if got is None:
        return None
    arrays, meta = got
    try:
        mesh = {n: trimesh.Trimesh(arrays[f"{i}_v"].astype(np.float64),
                                   arrays[f"{i}_f"].astype(np.int64), process=False)
                for i, n in enumerate(meta["names"])}
    except KeyError:
        return None
    merged = mesh.pop("__merged__")
    return merged, mesh, meta["report"]


def _write_model(key: str, merged: trimesh.Trimesh, parts: dict, rep: dict) -> None:
    from geo2stl.cache import write_array_cache  # lazy: patched geo2stl.cache.write_array_cache

    names = ["__merged__", *parts]
    meshes = [merged, *parts.values()]
    arrays = {}
    for i, m in enumerate(meshes):
        arrays[f"{i}_v"] = np.asarray(m.vertices, np.float64)
        f = np.asarray(m.faces)
        arrays[f"{i}_f"] = f.astype(np.int32 if len(m.vertices) < 2**31 else np.int64)
    write_array_cache("city_models", key, arrays, {"names": names, "report": rep}, keep_dtype=True)
