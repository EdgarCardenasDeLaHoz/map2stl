"""
city2stl/fetch.py — OSM Overpass/osmnx data fetchers.

Provides pure osmnx wrappers that fetch building, road, waterway, and POI
data from the OpenStreetMap Overpass API. No HTTP cache or server deps --
caching is handled at the router layer (app.server.routers.cities).

Server callers (``app.server.core.city_data`` and the city routers) import this module directly.

-- Legacy note --
city2stl/osm2stl.py had get_roads_osmnx() and get_rivers() which fetched
the same data using the old osmnx graph API. fetch_osm_data() here is the
modern replacement: it uses ox.features_from_bbox() (osmnx 2.x), applies
geometry simplification, fills heights, and dissolves touching buildings.
"""

from __future__ import annotations

import json
import logging
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout

logger = logging.getLogger(__name__)


class FetchCancelled(RuntimeError):
    """The caller's ``should_cancel`` returned True; layers not yet started were skipped."""


class OverpassUpstreamError(RuntimeError):
    """Every Overpass mirror failed to serve a layer the caller asked for.

    Distinct from a bbox that genuinely contains no buildings. The two used to be
    indistinguishable through the HTTP API: during the 2026-08-30 outage Naples answered 200 with
    an empty buildings collection while Palermo, hitting the same outage, correctly failed. An
    empty answer that is really an outage is a wrong answer, not a missing one, and it poisons
    the OSM cache and every export built on it.
    """


from geo2stl.geo import M_PER_DEG_LAT  # noqa: E402
from geo2stl.landcover_refine import OSM_LANDCOVER_TAGS  # noqa: E402
from geo2stl.osm import OVERPASS_ENDPOINTS as _OVERPASS_ENDPOINTS  # noqa: E402
from geo2stl.osm import (  # noqa: E402
    OverpassRemarkError,
    current_data_last,  # noqa: E402
    guard_osmnx_responses,
    mark_overpass_failure,
    use_overpass_endpoint,
)
from geo2stl.osm import healthy_overpass_endpoints as _healthy_overpass_endpoints  # noqa: E402
from geo2stl.osm import unconfirmed_overpass_endpoints as _unconfirmed  # noqa: E402,E501

# Per-request budget for the Overpass queries themselves. A city-sized
# buildings query on a healthy mirror is ~60 s; 300 s leaves room for a loaded
# one while still failing over in bounded time rather than hanging.
_OVERPASS_REQUEST_TIMEOUT_S = 300


# Road widths (total, metres) are defined in city2stl.roads (authoritative source).
# Imported here so fetch.py is the single osm-facing module without callers
# needing to know the internal split between roads.py and fetch.py.
from .cache_policy import CITY_PIPELINE_VERSION  # noqa: E402
from .heights import LANDMARK_TAG_COLS, _fill_heights, _reduce_buildings  # noqa: E402
from .rasterize import _count_verts, _empty_fc  # noqa: E402
from .roads import get_road_width_m as _get_road_width_m  # noqa: E402


def _patch_osmnx_remark_check(ox) -> None:
    """Kept for callers and tests; the guard lives in :func:`geo2stl.osm.guard_osmnx_responses`."""
    guard_osmnx_responses(ox)


def _log_fetch_failure(label: str, e: Exception) -> None:
    """One line for a network failure (an Overpass mirror down or slow is routine and the
    caller moves to the next one); the traceback only for anything else. A failed fetch used to
    log ~60 traceback lines each, burying real errors (seen 2026-10-02)."""
    import requests
    if isinstance(e, (requests.exceptions.RequestException, TimeoutError, ConnectionError)):
        logger.warning("OSM %s fetch failed: %s", label, type(e).__name__)
    else:
        logger.warning("OSM %s fetch failed: %s", label, e, exc_info=True)


def _is_mirror_error(e: BaseException) -> bool:
    """True for a failure of the request itself (network, timeout, an HTTP error status, an
    Overpass remark): worth another mirror. Anything else is a bug in our own processing of
    an answer, which every mirror would reproduce, so it must not blacklist mirrors."""
    import requests
    kinds: tuple = (requests.exceptions.RequestException, TimeoutError, ConnectionError,
                    OverpassRemarkError)
    try:
        from osmnx._errors import ResponseStatusCodeError
        kinds += (ResponseStatusCodeError,)
    except Exception:  # pragma: no cover - osmnx layout change
        pass
    return isinstance(e, kinds)


def _non_mirror_fc(label: str, e: BaseException) -> dict:
    """Empty collection for a layer whose own processing failed (not the request).

    Carries ``error`` so the layer reads as failed, plus ``non_mirror_error`` so
    :func:`_layers_failed` ignores it: another mirror would reproduce the bug, so no
    re-download, no blacklisting and no outage report. The other layers are unaffected.
    """
    logger.error("OSM %s processing failed (not a mirror error)", label, exc_info=e)
    fc = _empty_fc(str(e))
    fc["non_mirror_error"] = True
    return fc


def _insufficient_response_error():
    """osmnx's "no data" exception class, imported on first use.

    Importing osmnx costs ~3 s (it pulls in scikit-learn and matplotlib), paid by every test
    worker and server start that imports this module. ``except`` clauses evaluate their class
    only when an exception reaches them, so ``except _insufficient_response_error():`` loads
    osmnx only once a fetch (which uses osmnx anyway) has failed. Returns ``()`` when osmnx's
    layout changed: nothing matches, so every failure keeps the "worth another mirror" reading.
    """
    try:
        from osmnx._errors import InsufficientResponseError
    except Exception:  # pragma: no cover - osmnx layout change
        return ()
    return InsufficientResponseError


# ---------------------------------------------------------------------------
# Per-layer fetch helpers
# ---------------------------------------------------------------------------

def _to_metric(gdf):
    """
    Reproject to a CRS whose areas are true square metres.

    EPSG:3857 (Web Mercator) is conformal, not equal-area: its areas are
    inflated by sec^2(latitude) — 1.7x at 40 deg, 4x at 60 deg. Anything that
    compares a computed area against a threshold in m^2 (the ``min_area``
    building filter) or reports one in a log line must not use it. The local
    UTM zone is accurate to a fraction of a percent over a city-sized bbox.
    """
    try:
        return gdf.to_crs(gdf.estimate_utm_crs())
    except Exception as e:  # pragma: no cover - depends on pyproj grid availability
        logger.warning(f"UTM estimation failed ({e}); falling back to EPSG:3857 areas")
        return gdf.to_crs(epsg=3857)


def _features_or_none(ox, bbox, tags):
    """One ``features_from_bbox`` query, with "nothing matched" as a value rather than a raise.

    osmnx signals an empty result by raising, which is the wrong shape for a caller that runs
    several queries and merges them: most bboxes have no ``building:part`` at all, and letting
    that raise would throw away the footprints the other query did find. A genuine request
    failure still propagates, because failover has to be able to see it.
    """
    try:
        return ox.features_from_bbox(bbox, tags=tags)
    except _insufficient_response_error():
        return None


def _fetch_buildings(ox, bbox, tol_deg: float, simplify_tolerance: float, min_area: float) -> dict:
    try:
        import pandas as pd

        base_gdf = _features_or_none(ox, bbox, {"building": True})
        part_gdf = _features_or_none(ox, bbox, {"building:part": True})
        if base_gdf is None and part_gdf is None:
            logger.info("OSM buildings: none in region")
            return _empty_fc()
        if base_gdf is not None and part_gdf is not None:
            # Keep first occurrence for duplicated OSM ids returned by both queries.
            gdf = pd.concat([part_gdf, base_gdf], axis=0, copy=False)
            gdf = gdf.reset_index().drop_duplicates(subset=["element", "id"], keep="first")
            gdf = gdf.set_index(["element", "id"])
        elif base_gdf is not None:
            gdf = base_gdf
        else:
            gdf = part_gdf
        gdf = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
        # The OSM id ("way/123") identifies a building for landmark overrides
        # (city2stl.landmarks); osmnx keeps it in the (element, id) index.
        if gdf.index.nlevels == 2:
            gdf["osm_id"] = [f"{el}/{i}" for el, i in gdf.index]
        gdf = gdf.reset_index(drop=True)
        n_raw = len(gdf)
        if min_area > 0 and len(gdf):
            gdf_m = _to_metric(gdf)
            gdf = gdf[gdf_m.geometry.area >= min_area].reset_index(drop=True)
        logger.info(
            f"[buildings] raw={n_raw} features  after area filter (>={min_area} m^2): {len(gdf)} features"
        )
        if tol_deg > 0 and len(gdf):
            gdf_m_pre = _to_metric(gdf)
            verts_before = int(gdf_m_pre.geometry.apply(lambda g: sum(len(p.exterior.coords) for p in ([g] if g.geom_type == 'Polygon' else g.geoms))).sum())
            area_before  = float(gdf_m_pre.geometry.area.sum())
            gdf["geometry"] = gdf["geometry"].simplify(tol_deg, preserve_topology=True)
            gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
            gdf_m_post = _to_metric(gdf)
            verts_after = int(gdf_m_post.geometry.apply(lambda g: sum(len(p.exterior.coords) for p in ([g] if g.geom_type == 'Polygon' else g.geoms))).sum())
            area_after  = float(gdf_m_post.geometry.area.sum())
            area_delta_pct = (area_after - area_before) / area_before * 100 if area_before else 0
            logger.info(
                f"[buildings] geometry simplify (tol={simplify_tolerance} m): "
                f"vertices {verts_before} -> {verts_after} ({verts_after/verts_before*100:.1f}%)  |  "
                f"area {area_before/1e4:.2f} -> {area_after/1e4:.2f} ha  (d {area_delta_pct:+.2f}%)"
            )
        gdf = _fill_heights(gdf, default_m=10.0, lo=3.0, hi=300.0, levels_col='building:levels',
                            low_default=True)
        n_pre_dissolve = len(gdf)
        gdf_m_pre_d = _to_metric(gdf)
        area_pre_dissolve = float(gdf_m_pre_d.geometry.area.sum())
        gdf = _reduce_buildings_keeping_parts(gdf)
        gdf_m_post_d = _to_metric(gdf)
        area_post_dissolve = float(gdf_m_post_d.geometry.area.sum())
        area_dissolve_delta_pct = (area_post_dissolve - area_pre_dissolve) / area_pre_dissolve * 100 if area_pre_dissolve else 0
        logger.info(
            f"[buildings] dissolve: {n_pre_dissolve} -> {len(gdf)} features  |  "
            f"area {area_pre_dissolve/1e4:.2f} -> {area_post_dissolve/1e4:.2f} ha  (d {area_dissolve_delta_pct:+.2f}%)"
        )
        # Keep roof geometry tags so mesh generation can produce shaped roofs.
        # building:levels and min_height are also passed through for completeness.
        # osm_id + name/building/amenity/historic/tourism identify and classify
        # landmarks (city2stl.landmarks; CITY_PIPELINE_VERSION 4); ruins and
        # castle_type pick the low default (heights.default_height_for).
        keep = [
            "geometry", "height_m", "height_source",
            "roof:shape", "roof:height", "roof:levels",
            "roof:direction", "roof:orientation",
            "roof:colour", "roof:material",
            "building:levels", "min_height", "building:min_level", "building:part",
            *LANDMARK_TAG_COLS,
        ]
        gdf = gdf[[c for c in keep if c in gdf.columns]]
        return json.loads(gdf.to_json())
    except _insufficient_response_error() as e:
        logger.info(f"OSM buildings: none in region ({e})")
        return _empty_fc()
    except Exception as e:
        if not _is_mirror_error(e):
            return _non_mirror_fc("buildings", e)
        _log_fetch_failure("buildings", e)
        return _empty_fc(str(e))


def _reduce_buildings_keeping_parts(gdf):
    """Dissolve touching same-height buildings, except building parts and the
    outlines they belong to: those keep their own footprints and tags (roof shape,
    ``min_height``) so the city model can stack the parts (Simple 3D Buildings)."""
    import pandas as pd

    if "building:part" not in gdf.columns or not len(gdf):
        return _reduce_buildings(gdf)
    part = gdf["building:part"].notna() & ~gdf["building:part"].astype(str).str.lower().isin(["no"])
    if not part.any():
        return _reduce_buildings(gdf)
    parts = gdf[part]
    near = gdf.geometry.intersects(parts.geometry.union_all())
    keep = part | near
    plain = _reduce_buildings(gdf[~keep].reset_index(drop=True))
    return pd.concat([plain, gdf[keep].to_crs(plain.crs) if plain.crs else gdf[keep]],
                     ignore_index=True)


def _fetch_roads(ox, bbox) -> dict:
    try:
        G = ox.graph_from_bbox(bbox, network_type="drive")
        _, edges = ox.graph_to_gdfs(G)
        edges = edges.reset_index(drop=True)
        if "highway" in edges.columns:
            edges["road_width_m"] = edges["highway"].apply(_get_road_width_m)
        keep = ["geometry", "highway", "name", "lanes", "maxspeed", "road_width_m"]
        edges = edges[[c for c in keep if c in edges.columns]]
        return json.loads(edges.to_json())
    except _insufficient_response_error() as e:
        logger.info(f"OSM roads: none in region ({e})")
        return _empty_fc()
    except Exception as e:
        if not _is_mirror_error(e):
            return _non_mirror_fc("roads", e)
        _log_fetch_failure("roads", e)
        return _empty_fc(str(e))


#: ``tunnel`` values that put a waterway under the street (OSM: culvert, or a plain tunnel).
_UNDERGROUND_TUNNEL = {"yes", "culvert", "building_passage", "flooded"}


def _tag(props, key) -> str:
    v = props.get(key)
    return "" if v is None or (isinstance(v, float) and math.isnan(v)) else str(v).strip().lower()


def is_underground_water(props) -> bool:
    """True for a waterway line that runs under the street, so the city model must not cut it:
    ``tunnel=culvert|yes|...``, ``covered=yes``, ``location=underground``, or a negative
    ``layer`` (Granada: the Darro is vaulted under Plaza Nueva and Reyes Catolicos,
    way 584427308 ``tunnel=culvert`` + ``layer=-1``). Water areas are never dropped here."""
    if not _tag(props, "waterway"):
        return False
    if _tag(props, "tunnel") in _UNDERGROUND_TUNNEL or _tag(props, "covered") == "yes":
        return True
    if _tag(props, "location") in ("underground", "underwater"):
        return True
    try:
        return float(_tag(props, "layer") or 0) < 0
    except ValueError:
        return False


def _fetch_waterways(ox, bbox, tol_deg: float, simplify_tolerance: float) -> dict:
    try:
        water_tags = {
            "waterway": True,
            "natural":  ["water", "wetland", "coastline", "bay", "strait"],
            "landuse":  ["reservoir", "basin"],
            "place":    ["ocean", "sea"],
        }
        gdf = ox.features_from_bbox(bbox, tags=water_tags)
        gdf = gdf.reset_index(drop=True)
        _supported = {"Polygon", "MultiPolygon", "LineString", "MultiLineString"}
        gdf = gdf[gdf.geometry.notna() & gdf.geometry.geom_type.isin(_supported)].reset_index(drop=True)
        if len(gdf):
            under = gdf.apply(lambda r: is_underground_water(r), axis=1).astype(bool)
            if under.any():
                logger.info("[waterways] %d culverted / covered segment(s) left out", int(under.sum()))
                gdf = gdf[~under].reset_index(drop=True)
        if tol_deg > 0 and len(gdf):
            gdf_m_pre = _to_metric(gdf)
            poly_mask = gdf_m_pre.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
            verts_before = int(gdf_m_pre.geometry.apply(_count_verts).sum())
            area_before  = float(gdf_m_pre.geometry[poly_mask].area.sum()) if poly_mask.any() else 0.0
            gdf["geometry"] = gdf["geometry"].simplify(tol_deg, preserve_topology=True)
            gdf["geometry"] = gdf.geometry.make_valid()
            gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
            gdf_m_post = _to_metric(gdf)
            poly_mask_post = gdf_m_post.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
            verts_after = int(gdf_m_post.geometry.apply(_count_verts).sum())
            area_after  = float(gdf_m_post.geometry[poly_mask_post].area.sum()) if poly_mask_post.any() else 0.0
            area_delta_pct = (area_after - area_before) / area_before * 100 if area_before else 0
            logger.info(
                f"[waterways] geometry simplify (tol={simplify_tolerance} m): "
                f"vertices {verts_before} -> {verts_after} ({verts_after/verts_before*100:.1f}% of original)  |  "
                f"polygon area {area_before/1e4:.2f} -> {area_after/1e4:.2f} ha  (d {area_delta_pct:+.2f}%)"
            )
        else:
            gdf["geometry"] = gdf.geometry.make_valid()
            gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
        keep = ["geometry", "waterway", "natural", "name", "water"]
        gdf = gdf[[c for c in keep if c in gdf.columns]]
        return json.loads(gdf.to_json())
    except _insufficient_response_error() as e:
        logger.info(f"OSM waterways: none in region ({e})")
        return _empty_fc()
    except Exception as e:
        if not _is_mirror_error(e):
            return _non_mirror_fc("waterways", e)
        _log_fetch_failure("waterways", e)
        return _empty_fc(str(e))


def _fetch_pois(ox, bbox) -> dict:
    try:
        poi_tags = {"amenity": True, "tourism": True, "historic": True}
        gdf = ox.features_from_bbox(bbox, tags=poi_tags)
        gdf = gdf[gdf.geometry.geom_type == "Point"].reset_index(drop=True)
        keep = ["geometry", "amenity", "tourism", "historic", "name"]
        gdf = gdf[[c for c in keep if c in gdf.columns]]
        return json.loads(gdf.to_json())
    except _insufficient_response_error() as e:
        logger.info(f"OSM pois: none in region ({e})")
        return _empty_fc()
    except Exception as e:
        if not _is_mirror_error(e):
            return _non_mirror_fc("pois", e)
        _log_fetch_failure("pois", e)
        return _empty_fc(str(e))


def _fetch_polygon_layer(
    ox, bbox, tags: dict,
    height_default: float, height_lo: float, height_hi: float,
    keep_cols: list, label: str,
) -> dict:
    """Generic fetch for polygon-only layers (walls, towers, churches, fortifications).

    Fetches features, filters to Polygon/MultiPolygon, fills heights, trims columns.
    """
    try:
        gdf = ox.features_from_bbox(bbox, tags=tags)
        gdf = gdf.reset_index(drop=True)
        gdf = gdf[
            gdf.geometry.notna() &
            gdf.geometry.geom_type.isin({"Polygon", "MultiPolygon", "LineString", "MultiLineString"})
        ].reset_index(drop=True)
        gdf = _fill_heights(gdf, default_m=height_default, lo=height_lo, hi=height_hi)
        keep = ["geometry", "height_m", "height_source"] + keep_cols
        gdf = gdf[[c for c in keep if c in gdf.columns]]
        result = json.loads(gdf.to_json())
        logger.info(f"[{label}] fetched {len(gdf)} features")
        return result
    except _insufficient_response_error() as e:
        logger.info(f"OSM {label}: none in region ({e})")
        return _empty_fc()
    except Exception as e:
        if not _is_mirror_error(e):
            return _non_mirror_fc(f"{label}", e)
        _log_fetch_failure(f"{label}", e)
        return _empty_fc(str(e))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_osm_data(
    north: float, south: float, east: float, west: float,
    layers: list[str],
    simplify_tolerance: float = 0.5,
    min_area: float = 5.0,
    *,
    progress=None,
    on_mirror=None,
    should_cancel=None,
) -> dict:
    """
    Fetch OSM building, road, waterway, and POI data for a bounding box.

    Uses osmnx to query the Overpass API.  Returns a dict with one key per
    requested layer (buildings / roads / waterways / pois / walls / towers /
    churches / fortifications / green / builtup / railways), each value being a GeoJSON FeatureCollection.

    Optional hooks (the background city fetch, ``app/server/core/city_fetch_tasks.py``):
      progress(layer, state)  state is "fetching", "done" or "failed"; a layer that
                              failed on one mirror goes back to "fetching" on the next.
      on_mirror(endpoint)     called before each pass with the Overpass mirror in use.
      should_cancel()         checked before each layer starts and between passes;
                              when it returns True, raises :class:`FetchCancelled`.
                              Queries already in flight run to completion.

    Raises:
        RuntimeError  if osmnx is not installed.
        FetchCancelled  if ``should_cancel`` asked for it.
    """
    try:
        import osmnx as ox
    except ImportError as exc:
        raise RuntimeError("osmnx is not installed. Run: pip install osmnx") from exc
    _patch_osmnx_remark_check(ox)

    healthy = _healthy_overpass_endpoints()
    if not healthy:
        logger.warning("No Overpass mirror answered /status; trying them all anyway")
    # A failed /status probe is not proof the mirror cannot answer queries (maps.mail.ru answers
    # /status with 504 yet serves whole cities), so the mirrors that failed it are still tried,
    # after the ones that passed. ParkCity, 2026-12-06: private.coffee was the only mirror to
    # pass, failed in 3 s, and the fetch gave up without trying mail.ru.
    healthy = healthy + [e for e in _unconfirmed() if e not in healthy]
    # A mirror known to serve old data goes last (geo2stl.osm.MAX_DATA_LAG_S).
    healthy = current_data_last(healthy)
    if not healthy:
        raise RuntimeError(
            "No Overpass endpoint answered its /status probe: "
            + ", ".join(_OVERPASS_ENDPOINTS))

    # Convert simplification tolerance from metres to degrees (~111 km per degree)
    tol_deg = simplify_tolerance / M_PER_DEG_LAT

    # osmnx 2.x bbox format: (left, bottom, right, top) = (west, south, east, north)
    bbox = (west, south, east, north)

    # The layer fetchers swallow their own exceptions and return an empty
    # FeatureCollection carrying an ``error`` key, so a mirror that answers its
    # status probe and then 502s every query used to produce a "successful"
    # fetch with no buildings in it. Retry the whole set on the next healthy
    # mirror instead, and only give up when none of them can serve the layer
    # the caller actually came for.
    #
    # The layers of one pass are fetched concurrently (``_fetch_layers``), but
    # ``ox.settings`` is process-global, so the mirror only changes between
    # passes, after every thread of the previous one has returned. A layer can
    # therefore never be half-served by one mirror and half by the next; the
    # layers that failed are retried together on the next mirror, and the ones
    # that succeeded are kept.
    result: dict = {}
    pending = list(layers)
    # Hooks are only passed on when set, so a stand-in _fetch_layers with the
    # plain signature (tests) keeps working.
    hooks = {k: v for k, v in (("progress", progress), ("should_cancel", should_cancel)) if v}
    for attempt, endpoint in enumerate(healthy):
        if should_cancel and should_cancel():
            raise FetchCancelled("City fetch cancelled")
        if on_mirror:
            on_mirror(endpoint)
        use_overpass_endpoint(ox, endpoint, _OVERPASS_REQUEST_TIMEOUT_S)
        result.update(_fetch_layers(ox, bbox, pending, tol_deg,
                                    simplify_tolerance, min_area, **hooks))
        failed = _layers_failed(result, layers)
        if not failed:
            break
        mark_overpass_failure(endpoint)
        pending = failed
        remaining = len(healthy) - attempt - 1
        logger.warning(
            "Overpass %s returned no usable data for %s; %d mirror(s) left",
            endpoint, ",".join(failed), remaining)
    else:
        # Out of mirrors with the caller's own layers still failing. Returning the last empty
        # collection here would present an outage as an empty region.
        raise OverpassUpstreamError(
            f"All {len(healthy)} Overpass mirror(s) failed to serve "
            f"{', '.join(failed)}: {', '.join(healthy)}")

    result["city_pipeline_version"] = CITY_PIPELINE_VERSION
    return result


_LAYER_INFLIGHT: dict = {}   # cache key -> Future of the fetch in flight
_LAYER_LOCKS_GUARD = threading.Lock()


#: How long a caller waits for OSM lakes before the layer is skipped (user, 2026-10-03:
#: "Time limit, then skip"). The fetch carries on in the background and caches its
#: result, so the next preview or export gets the lakes without waiting.
LAKES_WAIT_S = 60.0
#: Same for the OSM land-use polygons of the land cover layer (``fetch_osm_landcover``):
#: the land cover answers with ESA alone after this and gets OSM on the next load.
LANDCOVER_WAIT_S = 20.0
_LAYER_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="osm-layer-bg")


def _fetch_and_cache_layer(key: str, layer: str, north: float, south: float, east: float,
                           west: float) -> dict:
    from geo2stl.cache import write_osm_cache
    try:
        fc = fetch_osm_data(north, south, east, west, [layer])[layer]
        if not fc.get("error"):
            write_osm_cache(key, fc)
        return fc
    finally:
        with _LAYER_LOCKS_GUARD:
            _LAYER_INFLIGHT.pop(key, None)


_LAKES_TAGS = {"natural": "water", "landuse": "reservoir"}


def _layer_fingerprint(layer: str) -> str:
    """Short hash of the layer's tag dict, so changing the tags changes the cache key."""
    import hashlib
    tags = {"lakes": _LAKES_TAGS,
            "landcover": OSM_LANDCOVER_TAGS}.get(layer)
    return hashlib.sha1(json.dumps(tags, sort_keys=True, default=str).encode()).hexdigest()[:8]


def _cached_layer(namespace: str, layer: str, north: float, south: float, east: float,
                  west: float, wait: float) -> dict:
    """One OSM polygon layer for a bbox, disk-cached under its own key (*namespace*),
    shared by callers asking at once; raises :class:`TimeoutError` after *wait* s while
    the fetch goes on and caches its result."""
    from geo2stl.cache import make_cache_key, read_osm_cache

    key = make_cache_key(f"{namespace}_{_layer_fingerprint(layer)}", north, south, east, west)
    cached = read_osm_cache(key)
    if cached is not None:
        return cached
    with _LAYER_LOCKS_GUARD:
        fut = _LAYER_INFLIGHT.get(key)
        if fut is None:
            fut = _LAYER_POOL.submit(_fetch_and_cache_layer, key, layer,
                                     north, south, east, west)
            _LAYER_INFLIGHT[key] = fut
    try:
        return fut.result(timeout=wait)
    except FuturesTimeout:
        raise TimeoutError(f"OSM {layer} took over {wait:.0f} s (Overpass is slow); left out "
                           "for now, cached once the fetch finishes") from None


def fetch_osm_lakes(north: float, south: float, east: float, west: float,
                    wait_s: float | None = None) -> dict:
    """OSM ``natural=water`` / reservoir polygons for a bbox, disk-cached.

    The source of the composite ``lakes`` terrain layer (``geo2stl.water_layers``).
    Cached in the OSM cache under its own key (namespace ``osm_lakes``), so it
    never collides with the city payload; an Overpass outage raises
    (:class:`OverpassUpstreamError`) instead of caching an empty region.

    Callers asking for the same lakes at once share one fetch (the 2D composite and the
    3D preview used to fetch them twice). A caller waits at most *wait_s*
    (``LAKES_WAIT_S``) and then gets :class:`TimeoutError`, which the composite reports
    as a skipped layer; the fetch goes on and caches its result (Lake George, 2026-10-03:
    the preview waited over 4 minutes on a slow Overpass).
    """
    return _cached_layer("osm_lakes", "lakes", north, south, east, west,
                         LAKES_WAIT_S if wait_s is None else wait_s)


def fetch_osm_landcover(north: float, south: float, east: float, west: float,
                        wait_s: float | None = None) -> dict:
    """OSM land-use / natural / leisure polygons (``geo2stl.landcover_refine.OSM_LANDCOVER_TAGS``)
    for a bbox, disk-cached under namespace ``osm_landcover``; same sharing and time limit
    (``LANDCOVER_WAIT_S``) as :func:`fetch_osm_lakes`. Drawn over ESA land cover by
    ``app/server/routers/_terrain/layers.py::get_terrain_esa_land_cover``."""
    return _cached_layer("osm_landcover", "landcover", north, south, east, west,
                         LANDCOVER_WAIT_S if wait_s is None else wait_s)


def _layers_failed(result: dict, layers: list[str]) -> list[str]:
    """Requested layers that came back empty *and* carrying a fetch error.

    An empty layer is not by itself a failure — plenty of bboxes genuinely have
    no city walls. The ``error`` key is what distinguishes "nothing there" from
    "the server refused", and only the latter is worth another mirror.
    """
    failed = []
    for name in layers:
        fc = result.get(name)
        if (isinstance(fc, dict) and fc.get("error") and not fc.get("features")
                and not fc.get("non_mirror_error")):
            failed.append(name)
    return failed


#: Overpass queries in flight at once. The public servers allow a couple of
#: slots per client; three keeps a 9-layer fetch well under the sequential time
#: without hammering a shared, donated service.
_MAX_CONCURRENT_LAYERS = 3


def _layer_jobs(ox, bbox, tol_deg: float, simplify_tolerance: float,
                min_area: float) -> dict:
    """Layer name -> zero-argument fetcher, in the order results are reported."""
    def polygon(tags, height_default, height_lo, height_hi, keep_cols, label):
        return lambda: _fetch_polygon_layer(
            ox, bbox, tags=tags,
            height_default=height_default, height_lo=height_lo, height_hi=height_hi,
            keep_cols=keep_cols, label=label,
        )

    return {
        "buildings": lambda: _fetch_buildings(ox, bbox, tol_deg, simplify_tolerance, min_area),
        "roads": lambda: _fetch_roads(ox, bbox),
        "waterways": lambda: _fetch_waterways(ox, bbox, tol_deg, simplify_tolerance),
        "pois": lambda: _fetch_pois(ox, bbox),
        "walls": polygon(
            {"historic": "city_wall", "barrier": "city_wall"},
            8.0, 2.0, 30.0, ["name"], "walls"),
        "towers": polygon(
            {"historic": ["tower", "watchtower", "fortification"],
             "man_made": ["defensive_works"],
             "tower:type": ["defensive", "watchtower", "bell_tower", "minaret"]},
            20.0, 5.0, 200.0, ["name"], "towers"),
        "churches": polygon(
            {"amenity": "place_of_worship"},
            15.0, 3.0, 150.0, ["name", "amenity", "religion"], "churches"),
        "fortifications": polygon(
            {"historic": ["fort", "castle", "fortress", "fortification"]},
            12.0, 3.0, 60.0, ["name", "historic"], "fortifications"),
        # F-SKY18 vegetation landmarks: parks / grass / forest / wood as
        # polygon areas, used to match pano vegetation regions by bearing.
        "green": polygon(
            {"leisure": ["park", "garden", "recreation_ground"],
             "landuse": ["grass", "forest", "meadow", "recreation_ground", "village_green"],
             "natural": ["wood", "scrub", "grassland"]},
            0.0, 0.0, 0.0, ["name", "leisure", "landuse", "natural"], "green"),
        # Built-up land for the city model's ``builtup`` layer: a flat plateau under
        # the buildings where they are too small to print one by one.
        "builtup": polygon(
            {"landuse": ["residential", "commercial", "retail", "industrial"]},
            0.0, 0.0, 0.0, ["name", "landuse"], "builtup"),
        # Surface rail for the city model (subways run underground and are left out).
        "railways": polygon(
            {"railway": ["rail", "light_rail", "tram", "narrow_gauge", "funicular"]},
            0.0, 0.0, 0.0, ["name", "railway"], "railways"),
        # Land cover polygons drawn over ESA WorldCover (geo2stl.landcover_refine).
        "landcover": polygon(
            OSM_LANDCOVER_TAGS, 0.0, 0.0, 0.0,
            ["landuse", "natural", "leisure", "water"], "landcover"),
        # Standing water for the composite ``lakes`` terrain layer (F-REGION);
        # geo2stl.water_layers drops rivers drawn as areas (water=river, ...).
        "lakes": polygon(
            _LAKES_TAGS,
            0.0, 0.0, 0.0, ["name", "natural", "water", "waterway", "landuse"], "lakes"),
    }


def _fetch_layers(ox, bbox, layers: list[str], tol_deg: float,
                  simplify_tolerance: float, min_area: float,
                  progress=None, should_cancel=None) -> dict:
    """One pass over the requested layers against the currently-set mirror.

    Up to ``_MAX_CONCURRENT_LAYERS`` layers are fetched at once; each is an
    independent Overpass round trip of 15-20 s, so running them one after
    another made a 9-layer city fetch take minutes. Every fetcher reports its
    own failure as an ``error`` key on an empty collection; a fetcher that raises
    anyway is recorded the same way, so one broken layer cannot lose the others.

    ``progress(layer, state)`` and ``should_cancel()`` are the hooks documented on
    :func:`fetch_osm_data`; a layer whose turn comes after cancellation is skipped,
    and the pass then raises :class:`FetchCancelled`.
    """

    jobs = _layer_jobs(ox, bbox, tol_deg, simplify_tolerance, min_area)
    wanted = [name for name in jobs if name in layers]
    if not wanted:
        return {}

    def run(name):
        if should_cancel and should_cancel():
            raise FetchCancelled(name)
        if progress:
            progress(name, "fetching")
        fc = jobs[name]()
        if progress:
            failed = isinstance(fc, dict) and fc.get("error") and not fc.get("features")
            progress(name, "failed" if failed else "done")
        return fc

    with ThreadPoolExecutor(max_workers=min(_MAX_CONCURRENT_LAYERS, len(wanted)),
                            thread_name_prefix="osm-layer") as pool:
        futures = {name: pool.submit(run, name) for name in wanted}
    result: dict = {}
    cancelled = False
    for name in wanted:
        try:
            result[name] = futures[name].result()
        except FetchCancelled:
            cancelled = True
        except Exception as e:
            if not _is_mirror_error(e):
                if progress:
                    progress(name, "failed")
                result[name] = _non_mirror_fc(name, e)
                continue
            _log_fetch_failure(f"{name}", e)
            if progress:
                progress(name, "failed")
            result[name] = _empty_fc(str(e))
    if cancelled:
        raise FetchCancelled("City fetch cancelled")
    return result
