"""Cadastre tower heights an image reading confirms, on the buildings of a city payload.

The user's rule (2026-12-23, docs/decisions/building-heights.md): a tower's cadastre height
(``co_catastro``: over ``TOWER_FLOORS`` floors, which ``publishable`` holds back) publishes when an
image reading of the same footprint agrees with it within ``co_catastro.TOWER_AGREE`` (25 %,
``|image - cadastre| / cadastre``). Without such a reading, or when every reading disagrees,
nothing changes.

    apply_cadastre_towers(buildings_fc, bbox, rows)  -> (new FeatureCollection, summary)
    image_readings(feats, rows, points)              -> {feature index: [(method, height_m)]}
    point_readings(bbox)                             -> the stored per-footprint readings in bbox

``city2stl/panorama_heights.py::apply_heights`` calls it after the report rows, so the preview,
the raster readers and the export all see it (``app/server/core/city/city_data.with_panorama_heights``).

Image readings of a footprint, whatever the chain holds:

- skyline report rows (any tier) that overlap it with IoU >= ``panorama_heights.MIN_IOU``: the
  drone / panorama median (``drone``), the satellite readings stored on the row (``lean``,
  ``stereo``, ``multiview``, ``ls``, ``geopose``, ``photo_mask``) and the facade floor count
  (``floors``: floors x storey);
- the stored readings files (``satellite.readings`` format, points at a footprint centroid):
  ``skyline/runs/satellite/<region>/readings.json`` and the photo-mask readings
  ``runs/<region>/03_seeds/photo_mask_readings.json`` (``photo_label.mask_heights.to_readings``);
- photo-solve readings (``panorama_heights.photo_rows``, method ``photo_solve``).

Not readings of the height: a shadow (a lower bound) and any reading flagged ``lower_bound``; a
stereo reading under ``tiers.SAT_MIN_M`` (as ``cadastre_heights._image_witness``).

Which features: a building whose height is not a measurement or a stated value
(``panorama_heights.KEEP_SOURCES``) and that no panorama / photo row changed. Only footprints with
a reading tall enough to agree with the lowest tower height are matched to the cadastre (the
layer comes from the disk cache only; a read never fetches it). A confirmed feature gets
``height_source`` ``cadastre``, ``height_tier`` ``cadastre_confirmed``, ``height_confirmed_by``
(the reading's method), ``height_confirm_m`` (its height), ``height_conf``
(``co_catastro.CONF_TOWER_CONFIRMED``), ``cadastre_floors`` and the previous
``height_prev_m`` / ``height_prev_source`` (``panorama_heights.strip_applied`` undoes it).
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from shapely.geometry import Point
from shapely.strtree import STRtree

from geo2stl.repo_paths import skyline_dir

logger = logging.getLogger(__name__)

SOURCE = "cadastre"
TIER = "cadastre_confirmed"
#: Properties this module writes besides height_m / height_source / height_tier.
WRITTEN = ("height_confirmed_by", "height_confirm_m", "height_conf", "cadastre_floors")
#: Satellite methods stored on a report row or in a readings file that read a roof height.
HEIGHT_METHODS = ("lean", "stereo", "multiview", "ls", "geopose", "photo_mask")
#: Readings files, relative to the repository root, globbed per region.
_SKYLINE_RUNS = skyline_dir() / "runs"
_REPO_RUNS = Path(__file__).resolve().parents[1] / "runs"
SAT_GLOB = (_SKYLINE_RUNS, "satellite/*/readings.json")
PHOTO_MASK_GLOB = (_REPO_RUNS, "*/03_seeds/photo_mask_readings.json")

_POINTS_MEMO: dict[str, tuple[tuple, list[dict]]] = {}


def _stamp(path: Path) -> tuple:
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def _stereo_ok(method: str, h: float) -> bool:
    from city2stl.height.agreement import SAT_MIN_M  # noqa: PLC0415
    return method != "stereo" or h >= SAT_MIN_M


def _file_points(path: Path) -> list[dict]:
    """``[{lon, lat, readings: [(method, h)]}]`` of one readings file, memoised by stamp."""
    from city2stl.height.satellite import readings as sr  # noqa: PLC0415

    key, stamp = str(path), _stamp(path)
    hit = _POINTS_MEMO.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    _meta, data = sr.load(path)
    out = []
    for v in data.values():
        try:
            lat, lon = float(v["lat"]), float(v["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        rs = [(r.method, float(r.height_m)) for r in v.get("readings") or []
              if r.method in HEIGHT_METHODS and not r.lower_bound and r.height_m
              and _stereo_ok(r.method, float(r.height_m))]
        if rs:
            out.append({"lon": lon, "lat": lat, "readings": rs, "file": path.name})
    _POINTS_MEMO[key] = (stamp, out)
    return out


def readings_files(globs=(SAT_GLOB, PHOTO_MASK_GLOB)) -> list[Path]:
    out = []
    for root, pattern in globs:
        try:
            out += sorted(Path(root).glob(pattern))
        except OSError:
            continue
    return out


def point_readings(bbox, files: list[Path] | None = None) -> list[dict]:
    """The stored per-footprint readings whose point lies in ``bbox`` (north, south, east, west)."""
    n, s, e, w = (float(v) for v in bbox)
    out = []
    for path in readings_files() if files is None else files:
        try:
            pts = _file_points(Path(path))
        except (OSError, ValueError) as exc:
            logger.warning("Readings %s unreadable: %s", path, exc)
            continue
        out += [p for p in pts if s <= p["lat"] <= n and min(w, e) <= p["lon"] <= max(w, e)]
    return out


def row_readings(row: dict) -> list[tuple[str, float]]:
    """The image readings a skyline report row carries (any tier)."""
    out = []

    def add(method, h):
        try:
            h = float(h)
        except (TypeError, ValueError):
            return
        if math.isfinite(h) and h > 0 and _stereo_ok(method, h):
            out.append((method, h))

    if int(row.get("n_views") or 0) > 0:
        add("drone", row.get("median_height_m"))
    for method, v in (row.get("satellite") or {}).items():
        if method in HEIGHT_METHODS and isinstance(v, (list, tuple)) and v:
            add(method, v[0])
    if row.get("floors") and row.get("storey_m"):
        try:
            add("floors", float(row["floors"]) * float(row["storey_m"]))
        except (TypeError, ValueError):
            pass
    return out


#: Grid cell (deg, ~330 m) of the reading-anchor prefilter: a footprint is parsed only when its
#: first vertex lies in the cell of a reading's point (or row centroid) or a neighbouring one.
_CELL_DEG = 0.003


def _first_vertex(geom) -> tuple[float, float] | None:
    c = (geom or {}).get("coordinates")
    try:
        while isinstance(c[0], (list, tuple)):
            c = c[0]
        return float(c[0]), float(c[1])
    except (TypeError, IndexError, ValueError):
        return None


def _near(feats: list[dict], anchors: list[tuple[float, float]]) -> list[int]:
    """Indices of the features whose first vertex is within a cell of an anchor (lon, lat)."""
    cells = {(math.floor(x / _CELL_DEG), math.floor(y / _CELL_DEG)) for x, y in anchors}
    near = {(cx + dx, cy + dy) for cx, cy in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    out = []
    for i, f in enumerate(feats):
        v = _first_vertex(f.get("geometry"))
        if v is not None and (math.floor(v[0] / _CELL_DEG), math.floor(v[1] / _CELL_DEG)) in near:
            out.append(i)
    return out


def _geometries(feats: list[dict], idx: list[int]) -> np.ndarray:
    if not idx:
        return np.zeros(0, dtype=object)
    return np.asarray(shapely.from_geojson([json.dumps(feats[i].get("geometry")) for i in idx],
                                           on_invalid="ignore"), dtype=object)


def _near_towers(polys: dict, layer, ds) -> dict:
    """The footprints of *polys* that touch a cadastre polygon with a tower count: only those
    can match a tower (``match_footprints`` takes the largest count of the parts it touches)."""
    from city2stl.height.providers import co_catastro as cc  # noqa: PLC0415

    fl = np.asarray(layer.floors, dtype=float)
    tall = np.flatnonzero(np.isfinite(fl) & (fl > cc.TOWER_FLOORS) & (fl < cc.MAX_FLOORS))
    if not len(tall) or not polys:
        return {}
    ids = list(polys)
    hit, _ = STRtree(layer.geometry[tall]).query(np.asarray([polys[i] for i in ids], dtype=object),
                                                 predicate="intersects")
    return {ids[k]: polys[ids[k]] for k in set(hit.tolist())}


def image_readings(feats: list[dict], rows=(), points=(), min_iou: float | None = None,
                   min_m: float = 0.0) -> dict[int, list[tuple[str, float]]]:
    """``{feature index: [(method, height_m)]}`` from report rows (footprint IoU >= ``min_iou``),
    stored readings and photo-solve rows (points: the smallest footprint holding them). Readings
    under ``min_m`` are left out, and only footprints near a remaining reading are parsed."""
    from city2stl.panorama_heights import MIN_IOU, _row_polygon  # noqa: PLC0415

    min_iou = MIN_IOU if min_iou is None else min_iou
    items = []   # (kind, anchor (lon, lat), payload, readings)
    for row in rows or ():
        pt = row.get("point_lonlat")
        if pt is not None:   # a photo-solve reading
            try:
                xy, h = (float(pt[0]), float(pt[1])), float(row["effective_height_m"])
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            if h > 0 and h >= min_m:
                items.append(("point", xy, None, [("photo_solve", h)]))
            continue
        rs = [r for r in row_readings(row) if r[1] >= min_m]
        poly = _row_polygon(row) if rs else None
        if poly is not None:
            c = poly.centroid
            items.append(("row", (c.x, c.y), poly, rs))
    for p in points or ():
        rs = [r for r in p["readings"] if r[1] >= min_m]
        if rs:
            items.append(("point", (float(p["lon"]), float(p["lat"])), None, rs))
    if not items or not feats:
        return {}
    idx = _near(feats, [it[1] for it in items])
    geoms = _geometries(feats, idx)
    keep = np.flatnonzero(~shapely.is_missing(geoms) & ~shapely.is_empty(geoms)) \
        if len(geoms) else np.zeros(0, int)
    if not len(keep):
        return {}
    valid = np.asarray(idx)[keep]
    geoms = geoms[keep]
    fixed = geoms
    bad = ~shapely.is_valid(fixed)
    fixed[bad] = shapely.buffer(fixed[bad], 0)
    areas = shapely.area(fixed)
    tree = STRtree(fixed)
    out: dict[int, list[tuple[str, float]]] = {}

    def at_point(lon: float, lat: float) -> int | None:
        pt = Point(lon, lat)
        hits = [int(k) for k in tree.query(pt, predicate="intersects")]
        return int(valid[min(hits, key=lambda k: areas[k])]) if hits else None

    for kind, xy, poly, rs in items:
        if kind == "point":
            i = at_point(*xy)
            if i is not None:
                out.setdefault(i, []).extend(rs)
            continue
        top_iou, top_i = 0.0, None
        for k in tree.query(poly):
            g = fixed[int(k)]
            union = g.union(poly).area
            iou = g.intersection(poly).area / union if union > 0 else 0.0
            if iou > top_iou:
                top_iou, top_i = iou, int(valid[int(k)])
        if top_i is not None and top_iou >= min_iou:
            out.setdefault(top_i, []).extend(rs)
    return out


def apply_cadastre_towers(buildings: dict, bbox, rows=(), *, points=None, layer=None,
                          ds=None) -> tuple[dict, dict]:
    """``buildings`` with the cadastre heights of towers an image reading confirms, and what
    happened. ``rows``: skyline report rows and photo-solve rows (:func:`image_readings`);
    ``points``: stored readings (default :func:`point_readings` of ``bbox``); ``layer`` / ``ds``:
    the cadastre (default the dataset covering ``bbox`` and its cached layer). ``buildings`` is
    not modified. Summary: ``dataset``, ``candidates`` (footprints with a reading tall enough),
    ``towers`` (of those, matched to a tower count), ``applied``, ``disagree`` and ``error``."""
    from city2stl.height.providers import co_catastro as cc  # noqa: PLC0415
    from city2stl.panorama_heights import APPLIED_PREFIXES, _keeps  # noqa: PLC0415

    summary: dict[str, Any] = {"dataset": None, "candidates": 0, "towers": 0, "applied": 0,
                               "disagree": 0, "confirmed_by": {}}
    feats = list((buildings or {}).get("features") or [])
    bbox = tuple(float(v) for v in bbox)
    ds = ds or cc.dataset_for(bbox)
    if ds is None or not feats:
        return buildings, summary
    summary["dataset"] = ds.name
    pts = point_readings(bbox) if points is None else points
    # the lowest reading that can agree with the lowest tower height
    floor_m = cc.height_m(ds, cc.TOWER_FLOORS + 1) * (1 - cc.TOWER_AGREE)
    readings = image_readings(feats, rows, pts, min_m=floor_m)

    def open_to(i: int) -> bool:
        src = str((feats[i].get("properties") or {}).get("height_source") or "")
        return not _keeps(src) and not src.startswith(APPLIED_PREFIXES)

    cand = {i: rs for i, rs in readings.items() if open_to(i)}
    summary["candidates"] = len(cand)
    if not cand:
        return buildings, summary
    if layer is None:
        layer = cc.fetch_layer(ds, cached_only=True)
    if layer is None:
        summary["error"] = f"cadastre layer {ds.name} not cached"
        return buildings, summary
    polys = {}
    for i in cand:
        g = shapely.from_geojson(json.dumps(feats[i].get("geometry")), on_invalid="ignore")
        if g is not None and not g.is_empty:
            polys[i] = g if g.is_valid else g.buffer(0)
    polys = _near_towers(polys, layer, ds)
    matches = cc.match_footprints(polys, layer=layer, ds=ds) if polys else {}
    for i, m in matches.items():
        if not m.defers or m.floors >= cc.MAX_FLOORS:
            continue
        summary["towers"] += 1
        hit = cc.confirming_reading(m.floors, m.height_m, cand[i])
        if hit is None:
            summary["disagree"] += 1
            continue
        method, h = hit
        props = dict(feats[i].get("properties") or {})
        props["height_prev_m"] = props.get("height_m")
        props["height_prev_source"] = props.get("height_source")
        props["height_m"] = round(float(m.height_m), 1)
        props["height_source"] = SOURCE
        props["height_tier"] = TIER
        props["height_confirmed_by"] = method
        props["height_confirm_m"] = round(h, 1)
        props["height_conf"] = cc.CONF_TOWER_CONFIRMED
        props["cadastre_floors"] = int(m.floors)
        feats[i] = {**feats[i], "properties": props}
        summary["applied"] += 1
        summary["confirmed_by"][method] = summary["confirmed_by"].get(method, 0) + 1
    if not summary["applied"]:
        return buildings, summary
    return {**buildings, "features": feats}, summary


__all__ = ["SOURCE", "TIER", "WRITTEN", "HEIGHT_METHODS", "apply_cadastre_towers",
           "image_readings", "point_readings", "readings_files", "row_readings"]
