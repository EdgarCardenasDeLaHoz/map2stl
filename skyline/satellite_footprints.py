"""Microsoft Global ML Building Footprints fetcher + OSM merger (F-SKY8).

The map2stl pipeline relies on OSM building polygons as the structural
anchor for the skyline-CV matcher. In sparse-OSM regions (Cartagena's
Bocagrande waterfront is the canonical example) entire rows of visible
towers have no OSM polygon — the matcher sees them in the SegFormer
mask but has nothing to assign. Microsoft's Global ML Building Footprints
(open data, ODbL) is derived from Bing aerial imagery and covers those
buildings.

Two-step flow:
  1. Fetch the dataset-links CSV (cached) to find which quadkey-9 tile(s)
     overlap a region's bbox and where to download them from.
  2. Fetch those tiles (cached, ~10-50 MB each), parse the GeoJSONL
     features, and filter to the bbox.

Then the merge step turns the surviving polygons into
``BuildingRecord`` entries and de-dups against existing OSM polygons
by IoU. OSM wins ties (it has height tags and stable feature IDs).

Cache layout (``runs/satellite_footprints_cache/``):
  dataset-links.csv          — index of all available tiles, ~7 MB
  qk_<quadkey>.geojsonl      — decompressed tile content, ~50 MB / tile

All filesystem I/O is gitignored via the existing ``runs/`` exclusion.

See ``docs/plans/done/skyline/F-SKY8-satellite-footprints.md``.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import logging
import math
from pathlib import Path

import requests
from shapely.geometry import box, shape
from shapely.strtree import STRtree

from geo2stl.geo import M_PER_DEG_LAT, m_per_deg_lon

from ._core.types import BuildingRecord
from ._core.util import _polygon_area_m2

logger = logging.getLogger(__name__)

_MS_DATASET_LINKS_URL = (
    "https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv"
)
_CACHE_DIR = Path(__file__).parent / "runs" / "satellite_footprints_cache"
_QUADKEY_ZOOM = 9


def _lonlat_to_quadkey(lon: float, lat: float, zoom: int = _QUADKEY_ZOOM) -> str:
    """Compute the Bing/Microsoft Buildings quadkey for a lon/lat.

    Quadkey is the Bing-style tile encoding: at zoom z the world is a
    2^z × 2^z grid; each tile gets a base-4 quadkey from the
    interleaved (x, y) bits, root-first.
    """
    n = 1 << zoom
    x = int(math.floor((lon + 180.0) / 360.0 * n))
    sinlat = math.sin(math.radians(lat))
    y = int(math.floor(
        (0.5 - math.log((1 + sinlat) / (1 - sinlat)) / (4 * math.pi)) * n
    ))
    x = max(0, min(n - 1, x))
    y = max(0, min(n - 1, y))
    chars: list[str] = []
    for i in range(zoom, 0, -1):
        digit = 0
        mask = 1 << (i - 1)
        if x & mask:
            digit += 1
        if y & mask:
            digit += 2
        chars.append(str(digit))
    return "".join(chars)


def _bbox_quadkeys(
    bbox: tuple[float, float, float, float],
    zoom: int = _QUADKEY_ZOOM,
) -> set[str]:
    """Quadkey tiles that overlap a bbox (S, W, N, E). For small bboxes
    (< 50 km) this is usually 1–4 tiles."""
    south, west, north, east = bbox
    qks: set[str] = set()
    for lat in (south, north, (south + north) * 0.5):
        for lon in (west, east, (west + east) * 0.5):
            qks.add(_lonlat_to_quadkey(lon, lat, zoom))
    return qks


def _load_dataset_links() -> dict[str, tuple[str, int]]:
    """Fetch (cached) the Microsoft Buildings dataset-links CSV; return
    a dict mapping quadkey → (tile download URL, listed size in bytes).
    Multiple tiles share a quadkey across countries; we keep the largest
    (most-populated) entry per quadkey since that's the one that matters
    for skyline work in metro areas."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = _CACHE_DIR / "dataset-links.csv"
    if not csv_path.exists():
        r = requests.get(_MS_DATASET_LINKS_URL, timeout=120)
        r.raise_for_status()
        csv_path.write_bytes(r.content)

    qk_to: dict[str, tuple[int, str]] = {}
    with csv_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            qk = (row.get("QuadKey") or "").strip()
            url = (row.get("Url") or "").strip()
            size_str = (row.get("Size") or "").strip()
            if not qk or not url:
                continue
            size_bytes = _parse_size(size_str)
            prev = qk_to.get(qk)
            if prev is None or size_bytes > prev[0]:
                qk_to[qk] = (size_bytes, url)
    return {qk: (url, size) for qk, (size, url) in qk_to.items()}


def _parse_size(size_str: str) -> int:
    """Parse Microsoft's human-readable size strings ("12.2MB", "70.1KB",
    "570B") to bytes. Forgiving; returns 0 on unknown shapes."""
    size_str = size_str.strip()
    if not size_str:
        return 0
    # Longest suffix first: "37.2MB" also ends with "B".
    units = {"GB": 1024 ** 3, "MB": 1024 ** 2, "KB": 1024, "B": 1}
    for suffix, mult in units.items():
        if size_str.endswith(suffix):
            try:
                return int(float(size_str[: -len(suffix)]) * mult)
            except ValueError:
                return 0
    try:
        return int(size_str)
    except ValueError:
        return 0


def _fetch_tile(qk: str, url: str, listed_size: int = 0) -> Path | None:
    """Download a quadkey tile to the cache and return the path to the
    decompressed GeoJSONL file. Returns None on fetch failure.

    A cached file smaller than the listed (compressed) size came from a
    smaller tile for the same quadkey (before ``_parse_size`` read
    "MB"/"KB" correctly, stub country tiles won), so it is fetched again."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out_path = _CACHE_DIR / f"qk_{qk}.geojsonl"
    if out_path.exists() and out_path.stat().st_size >= 0.9 * listed_size:
        return out_path
    try:
        r = requests.get(url, timeout=300)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
        logger.warning(f"[ms_buildings] tile fetch failed qk={qk}: {e}")
        return None
    content = r.content
    if content[:2] == b"\x1f\x8b":
        try:
            content = gzip.decompress(content)
        except Exception as e:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
            logger.warning(f"[ms_buildings] gzip decompress failed qk={qk}: {e}")
            return None
    try:
        out_path.write_bytes(content)
    except Exception as e:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
        logger.warning(f"[ms_buildings] cache write failed qk={qk}: {e}")
        return None
    return out_path


def fetch_microsoft_buildings_for_bbox(
    bbox: tuple[float, float, float, float],
) -> list[dict]:
    """Return Microsoft Building polygons whose footprint intersects the
    bbox ``(south, west, north, east)``.

    Each result is ``{"geometry": <shapely Polygon>, "source":
    "ms_buildings"}``. Returns an empty list (with a warning to stdout)
    on any fetch error — the pipeline keeps running with OSM-only.
    """
    qks = _bbox_quadkeys(bbox)
    if not qks:
        return []
    try:
        links = _load_dataset_links()
    except Exception as e:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
        logger.warning(f"[ms_buildings] dataset-links fetch failed: {e}")
        return []

    south, west, north, east = bbox
    bbox_poly = box(west, south, east, north)

    out: list[dict] = []
    for qk in sorted(qks):
        link = links.get(qk)
        if link is None:
            continue
        tile_path = _fetch_tile(qk, *link)
        if tile_path is None:
            continue
        with tile_path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    feat = json.loads(line)
                    geom = feat.get("geometry")
                    if not geom:
                        continue
                    poly = shape(geom)
                    if not poly.is_valid or poly.is_empty:
                        continue
                    if not poly.intersects(bbox_poly):
                        continue
                    # Microsoft's properties.height: -1 means "not
                    # computed" (most non-US regions); a positive value
                    # means a real ML-derived height in meters. Pass it
                    # through when valid; rare for South America but
                    # automatic for any US tile.
                    props = feat.get("properties") or {}
                    raw_h = props.get("height")
                    height_m: float | None = None
                    if isinstance(raw_h, (int, float)) and raw_h > 0.5:
                        height_m = float(raw_h)
                    out.append({
                        "geometry": poly,
                        "source": "ms_buildings",
                        "height_m": height_m,
                    })
                except Exception:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
                    continue
    return out


def _estimate_ms_osm_offset(
    sat_polygons: list[dict],
    osm_geoms: list,
    tree: STRtree | None,
    seed_lat: float,
    *,
    pair_max_dist_m: float = 30.0,
    area_ratio_lo: float = 0.5,
    area_ratio_hi: float = 2.0,
    min_pairs: int = 8,
) -> tuple[float, float] | None:
    """Estimate the global (lon, lat) offset between the MS and OSM sources
    (F-SKY17).

    OSM and Microsoft ML footprints are independently georeferenced, so the
    same building is positionally offset between them; the area-IoU dedup
    then fails to merge the pair. We estimate the offset as the *median*
    centroid displacement (MS − OSM) over near-neighbour pairs that are
    plausibly the same building (close centroids + similar area), then the
    caller translates all MS polygons by ``-offset`` before dedup.

    Returns ``(dlon, dlat)`` in degrees, or ``None`` when fewer than
    ``min_pairs`` plausible pairs are found (offset unreliable → caller
    proceeds without registration).
    """
    if tree is None or not osm_geoms:
        return None
    mlat = M_PER_DEG_LAT
    mlon = m_per_deg_lon(seed_lat)
    dx_list: list[float] = []
    dy_list: list[float] = []
    for s in sat_polygons:
        sg = s.get("geometry")
        if sg is None or sg.is_empty:
            continue
        sc = sg.centroid
        # Nearest OSM polygon by geometry; STRtree.nearest returns an index.
        try:
            idx = int(tree.nearest(sg))
        except Exception:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
            continue
        og = osm_geoms[idx]
        oc = og.centroid
        dlon = sc.x - oc.x
        dlat = sc.y - oc.y
        dist_m = math.hypot(dlon * mlon, dlat * mlat)
        if dist_m > pair_max_dist_m:
            continue
        # Similar-area gate so we pair building↔building, not a small MS
        # polygon against a large OSM block that merely happens to be near.
        oa = og.area
        sa = sg.area
        if oa <= 0.0 or sa <= 0.0:
            continue
        ratio = sa / oa
        if ratio < area_ratio_lo or ratio > area_ratio_hi:
            continue
        dx_list.append(dlon)
        dy_list.append(dlat)
    if len(dx_list) < min_pairs:
        return None
    import statistics
    return (statistics.median(dx_list), statistics.median(dy_list))


def merge_satellite_into_osm(
    osm_buildings: list[BuildingRecord],
    sat_polygons: list[dict],
    *,
    iou_dedup_threshold: float = 0.5,
    register_to_osm: bool = True,
) -> list[BuildingRecord]:
    """Add satellite polygons as additional ``BuildingRecord`` entries,
    skipping ones that duplicate an existing OSM polygon (interval IoU
    over polygon areas ≥ ``iou_dedup_threshold``).

    Satellite-sourced records carry ``height_tag_m=None`` and
    ``height_source="ms_buildings"`` — the existing
    ``_height_proxy`` sqrt-area fallback then governs their downstream
    weighting. ``feature_id`` gets a stable ``ms_<hash>`` prefix so the
    matcher can use it like any OSM id.

    When ``register_to_osm`` is set (default), the MS polygons are first
    shifted by the estimated global MS→OSM offset (F-SKY17) so the dedup
    sees aligned polygons and the matcher inherits corrected geometry.
    """
    if not sat_polygons:
        return osm_buildings
    osm_geoms = [b.geometry for b in osm_buildings if b.geometry is not None]
    # Spatial index over OSM polygons — without it the per-satellite-
    # polygon dedup loop is O(N × M) which is 45M shapely ops on a
    # Cartagena-scale region (≈ 12 hours). STRtree's bbox prefilter cuts
    # that to ~10 candidates per satellite polygon (a few seconds total).
    tree = STRtree(osm_geoms) if osm_geoms else None

    # ── F-SKY17: register MS→OSM before dedup ───────────────────────────────
    # Estimate the global offset from near-neighbour pairs and translate all
    # MS polygons by -offset, so positionally-offset twins now overlap and the
    # IoU dedup can merge them (instead of keeping both).
    if register_to_osm and tree is not None:
        seed_lat = osm_buildings[0].centroid_lat if osm_buildings else 0.0
        offset = _estimate_ms_osm_offset(sat_polygons, osm_geoms, tree, seed_lat)
        if offset is not None:
            from shapely.affinity import translate
            dlon, dlat = offset
            mlat = M_PER_DEG_LAT
            mlon = m_per_deg_lon(seed_lat)
            shifted: list[dict] = []
            for s in sat_polygons:
                sg = s.get("geometry")
                if sg is None or sg.is_empty:
                    shifted.append(s)
                    continue
                shifted.append({**s, "geometry": translate(sg, xoff=-dlon, yoff=-dlat)})
            sat_polygons = shifted
            logger.info(f"[ms_buildings] F-SKY17 registered MS->OSM by "
                        f"({-dlon * mlon:.1f}, {-dlat * mlat:.1f}) m before dedup")
        else:
            logger.info("[ms_buildings] F-SKY17 skipped — too few plausible "
                        "OSM/MS pairs to estimate offset")

    out: list[BuildingRecord] = list(osm_buildings)
    added = 0
    for s in sat_polygons:
        sg = s.get("geometry")
        if sg is None or sg.is_empty:
            continue
        is_dup = False
        if tree is not None:
            candidate_idxs = tree.query(sg)
            for idx in candidate_idxs:
                og = osm_geoms[int(idx)]
                try:
                    inter = og.intersection(sg).area
                    if inter <= 0.0:
                        continue
                    union = og.union(sg).area
                    if union > 0.0 and inter / union >= iou_dedup_threshold:
                        is_dup = True
                        break
                except Exception:  # noqa: BLE001 reason: per-item fetch or parse; one bad item must not lose the batch or run
                    continue
        if is_dup:
            continue
        centroid = sg.centroid
        # Stable id derived from polygon WKT — re-running on the same
        # tile produces the same ids.
        fid = "ms_" + hashlib.md5(sg.wkt.encode("utf-8")).hexdigest()[:8]
        # _polygon_area_m2 takes a lon/lat ring, not a shapely geometry.
        # Passing the polygon raised, and the old fallback stored sg.area
        # in deg² (~1e-7), which made _height_proxy return 0.6 m for every
        # satellite record (audit 2026-10-05).
        parts = list(getattr(sg, "geoms", [sg]))
        area_m2 = sum(_polygon_area_m2(list(p.exterior.coords)) for p in parts)
        # Surface a Microsoft-derived height when the source had one
        # (US tiles; -1 elsewhere → None here). Tagged satellite records
        # get the same downstream treatment as OSM-tagged ones.
        sat_height = s.get("height_m")
        out.append(BuildingRecord(
            feature_id=fid,
            name="",
            geometry=sg,
            centroid_lat=float(centroid.y),
            centroid_lon=float(centroid.x),
            height_tag_m=sat_height,
            height_source=(
                "ms_buildings_height" if sat_height is not None
                else "ms_buildings"),
            area_m2=area_m2,
        ))
        added += 1
    logger.info(f"[ms_buildings] merged {added} satellite polygons "
                f"({len(sat_polygons) - added} de-duped) into "
                f"{len(osm_buildings)} OSM => {len(out)} total")
    return out
