"""The OSM cache lookup: the exact entry, else one derived from a finer / larger entry.

Also the stale-cache fallback and the low-default-height pass applied on read."""

from __future__ import annotations

import json
import logging
import math

import numpy as np
import shapely

import geo2stl.cache as _gc
from app.server.core.storage.cache import osm_cache_key, read_osm_cache, write_osm_cache
from city2stl.cache_policy import (
    CITY_PIPELINE_VERSION,
    city_cache_missing_building_parts,
    city_cache_missing_height_source,
    city_cache_stale_buildings_only,
)
from city2stl.heights import apply_levels_heights, apply_low_default_heights
from geo2stl.cache import list_osm_cache_params, write_osm_cache_params
from geo2stl.geo import M_PER_DEG_LAT, bbox_diagonal_km

logger = logging.getLogger(__name__)

def with_low_default_heights(payload: dict) -> dict:
    """``payload`` with its default-height ruins and fortress enclosures, and its
    ruins whose height came from a levels tag, at 3 m with ``height_source``
    ``"default"`` (``city2stl.heights.apply_low_default_heights``), and its
    floor-count heights re-derived with the current roof-floor rule
    (``city2stl.heights.apply_levels_heights``), applied on read so city caches
    written before those rules need no refetch (no cache version bump).
    Idempotent; the payload passed in is not mutated."""
    fc = payload.get("buildings") if isinstance(payload, dict) else None
    if not _is_fc(fc):
        return payload
    fc, n_levels = apply_levels_heights(fc)
    fc, n = apply_low_default_heights(fc)
    if not (n or n_levels):
        return payload
    if n_levels:
        logger.info("Re-derived %d floor-count heights", n_levels)
    if n:
        logger.info("Lowered %d ruins / enclosures to the 3 m default", n)
    return {**payload, "buildings": fc}


def _serve_stale_or_raise(exc: Exception, north, south, east, west, layers, tol, min_area,
                          key: str) -> dict:
    """No Overpass mirror answered: serve an outdated cached payload, flagged, or re-raise.

    The payload is the exact entry or one derived from a finer / enclosing entry, taken
    whatever its pipeline version (an old payload still has the right footprints; its
    heights may be older). It carries ``stale_cache_warning`` and is never written back,
    so the next request tries Overpass again.
    """
    stale = _stale_payload(north, south, east, west, layers, tol, min_area, key)
    if not stale:
        raise exc
    version = int(stale.get("city_pipeline_version") or 0)
    msg = (f"Overpass is not answering ({exc}); using an outdated cached copy of the city "
           f"data (pipeline v{version}, current v{CITY_PIPELINE_VERSION}). Re-fetch once "
           f"Overpass is back.")
    logger.warning(msg)
    return {**stale, "cache_key": key, "stale_cache_warning": msg}


def _stale_payload(north, south, east, west, layers, tol, min_area, key: str) -> dict:
    """Any cached payload holding every requested layer, outdated or not, else ``{}``."""
    def has_all(p: dict) -> bool:
        return bool(p) and all(_is_fc(p.get(n)) for n in layers)

    exact = read_osm_cache(key) or {}
    if has_all(exact):
        return exact
    for cand in _candidates(north, south, east, west, tol, min_area):
        src = read_osm_cache(cand["key"]) or {}
        if has_all(src):
            return derive_city_payload(src, float(cand["tol"]), float(cand["min_area"]),
                                       north, south, east, west, float(tol), float(min_area))
    return {}


# ---------------------------------------------------------------------------
# Cache lookup: the exact entry, else one derived from a finer / larger entry
# ---------------------------------------------------------------------------

# Tolerances (m) and min_areas (m^2) probed for entries written before the params
# sidecar existed: their key is a hash of the values' repr, so only a guess finds
# them. Panel defaults, the SDK's and the older build's values.
_LEGACY_TOLS = (0, 0.1, 0.25, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5, 10)
_LEGACY_AREAS = (0, 1, 2, 5, 10, 20, 25, 30, 50, 100, 200)
#: Layers whose features depend on (tolerance, min_area); the rest are fetched as-is.
_TOL_LAYERS = ("buildings", "waterways")


def _params(north, south, east, west, tol, min_area, **extra) -> dict:
    return {"north": north, "south": south, "east": east, "west": west,
            "tol": tol, "min_area": min_area, **extra}


#: Upper bound on a simplification tolerance, for lookups that accept any.
_ANY_TOLERANCE_M = 1000.0


#: A cached entry for a box larger than this (diagonal km) with no buildings, roads and
#: waterways at all is treated as poisoned. An overloaded Overpass mirror answered such boxes
#: with a "timed out" remark that older code cached as an empty result (Snowbird, 2026-12);
#: no real 2 km+ area is empty of all three.
SUSPECT_EMPTY_MIN_DIAGONAL_KM = 2.0


def _is_poisoned_empty(payload: dict, north, south, east, west) -> bool:
    """True for a cache entry with buildings, roads AND waterways all present and empty over
    a box above ``SUSPECT_EMPTY_MIN_DIAGONAL_KM``. Callers treat it as a miss, so the layers
    are refetched (and the entry rewritten) rather than served; logs a warning."""
    if not payload or bbox_diagonal_km({"north": north, "south": south, "east": east,
                                        "west": west}) <= SUSPECT_EMPTY_MIN_DIAGONAL_KM:
        return False
    for name in ("buildings", "roads", "waterways"):
        fc = payload.get(name)
        if not _is_fc(fc) or fc.get("features"):
            return False
    logger.warning("Ignoring cached OSM entry %s: buildings, roads and waterways are all empty "
                   "over a %.1f km box (likely an Overpass timeout cached as 'nothing there'); "
                   "refetching", str(payload.get("cache_key", ""))[:8],
                   bbox_diagonal_km({"north": north, "south": south, "east": east, "west": west}))
    return True


def _usable(payload: dict) -> bool:
    """A payload get_city_layers would serve as it is (no layer outdated)."""
    return (bool(payload) and not city_cache_missing_height_source(payload)
            and not city_cache_missing_building_parts(payload))


def _bbox4(n, s, e, w) -> tuple[float, ...]:
    return tuple(round(float(v), 4) for v in (n, s, e, w))


def _variants(v: float) -> list:
    """``v`` as a key may have seen it: ``3`` and ``3.0`` hash differently."""
    return [float(v), int(v)] if float(v).is_integer() else [float(v)]


def _bbox_area(m: dict) -> float:
    return (float(m["north"]) - float(m["south"])) * (float(m["east"]) - float(m["west"]))


def _candidates(north, south, east, west, tol, min_area) -> list[dict]:
    """Cached entries this request can be derived from, best first.

    Finer or equal (``tol`` and ``min_area`` not above the request's) and covering
    the bbox. Exact-bbox entries first, then the smallest enclosing bbox; within
    those the coarsest settings (least work, closest to what a fetch returns).
    """
    req = _bbox4(north, south, east, west)
    n, s, e, w = req
    found: dict[str, dict] = {}
    for m in list_osm_cache_params():
        try:
            mn, ms, me, mw = _bbox4(m["north"], m["south"], m["east"], m["west"])
            ok = (float(m["tol"]) <= tol and float(m["min_area"]) <= min_area
                  and mn >= n and ms <= s and me >= e and mw <= w)
        except (KeyError, TypeError, ValueError):
            continue
        if ok:
            found[m["key"]] = m
    osm_dir = _gc.CACHE_ROOT / "osm"
    for t in (x for x in (*_LEGACY_TOLS, tol) if x <= tol):
        for a in (x for x in (*_LEGACY_AREAS, min_area) if x <= min_area):
            for tv in _variants(t):
                for av in _variants(a):
                    k = osm_cache_key(north, south, east, west, tv, av)
                    if k not in found and (osm_dir / f"{k}.json.gz").exists():
                        found[k] = {**_params(n, s, e, w, float(t), float(a)), "key": k,
                                    "legacy": True}
    return sorted(found.values(),
                  key=lambda m: (_bbox4(m["north"], m["south"], m["east"], m["west"]) != req,
                                 _bbox_area(m), -float(m["tol"]), -float(m["min_area"])))


def _is_fc(v) -> bool:
    return isinstance(v, dict) and isinstance(v.get("features"), list)


def derive_city_payload(payload: dict, src_tol: float, src_min_area: float,
                        north: float, south: float, east: float, west: float,
                        tol: float, min_area: float) -> dict:
    """``payload`` (fetched at ``src_tol`` / ``src_min_area`` for a bbox covering this
    one) as a fetch at ``tol`` / ``min_area`` for this bbox would about return it.

    Features intersecting the bbox are kept whole (Overpass returns them so);
    buildings below ``min_area`` m^2 are dropped; buildings and waterways are
    re-simplified at ``tol`` m (Douglas-Peucker on the finer outline: within
    ``tol`` of a direct fetch's). Other layers do not depend on either setting.
    Areas use the equirectangular scale at the bbox centre (a fraction of a
    percent from the UTM areas ``city2stl.fetch`` uses, over a city). The fetch
    filters by area *before* dissolving touching same-height buildings, this
    after, so a small building dissolved into a neighbour stays: that only keeps
    detail.
    """
    lat = math.radians((north + south) / 2)
    m2_per_deg2 = M_PER_DEG_LAT * M_PER_DEG_LAT * math.cos(lat)
    bbox = shapely.box(west, south, east, north)
    out = {k: v for k, v in payload.items() if not _is_fc(v)}
    for name, fc in payload.items():
        if not _is_fc(fc):
            continue
        feats = [f for f in fc["features"] if f.get("geometry")]
        if not feats:
            out[name] = fc
            continue
        geoms = shapely.from_geojson([json.dumps(f["geometry"]) for f in feats], on_invalid="ignore")
        keep = ~shapely.is_missing(geoms) & shapely.intersects(geoms, bbox)
        if name == "buildings" and min_area > src_min_area:
            keep &= shapely.area(geoms) * m2_per_deg2 >= min_area
        changed = np.zeros(len(feats), bool)
        if name in _TOL_LAYERS and tol > src_tol:
            idx = np.flatnonzero(keep)
            simple = shapely.simplify(geoms[idx], tol / M_PER_DEG_LAT, preserve_topology=True)
            if name == "waterways":
                simple = shapely.make_valid(simple)
            geoms[idx] = simple
            keep[idx] &= ~shapely.is_empty(simple)
            changed[idx] = True
        new_feats = []
        for k in np.flatnonzero(keep):
            f = feats[k]
            if changed[k]:
                f = {**f, "geometry": json.loads(shapely.to_geojson(geoms[k]))}
            new_feats.append(f)
        out[name] = {**fc, "features": new_feats}
    return out


def lookup_city_layers(north: float, south: float, east: float, west: float,
                       layers: list[str], simplify_tolerance: float = 0.5,
                       min_area: float = 5.0, *, write: bool = True) -> tuple[dict, str]:
    """The cached payload for this request, never fetched: ``(payload, status)``.

    ``status``: ``"exact"`` (the entry for this key); ``"derived"`` (from a finer
    or enclosing entry, :func:`derive_city_payload`, and written under this key
    when ``write``); ``"stale_buildings"`` (the entry - or a candidate's derived
    layers - minus an outdated buildings layer, which the caller refetches); ``"stale"`` (the entry is outdated and
    nothing could be derived); ``"missing"``. Staleness rules are
    ``city2stl.cache_policy``'s, for the exact entry and every candidate alike.
    """
    key = osm_cache_key(north, south, east, west, simplify_tolerance, min_area)
    cached = read_osm_cache(key) or {}
    status = "exact" if cached else "missing"
    if cached and not city_cache_missing_height_source(cached) \
            and city_cache_stale_buildings_only(cached):
        # Only the buildings' columns changed since this payload was written:
        # keep the other layers and re-fetch buildings.
        logger.info("Re-fetching buildings of an older OSM cache payload: %s", key)
        return ({k: v for k, v in cached.items() if k not in ("buildings", "city_pipeline_version")},
                "stale_buildings")
    if cached and not _usable(cached):
        logger.info("Ignoring stale OSM cache payload: %s", key)
        cached, status = {}, "stale"
    elif cached and _is_poisoned_empty(cached, north, south, east, west):
        cached, status = {}, "stale"
    if cached and all(n in cached for n in layers):
        return cached, status
    base = dict(cached)
    supplier = None   # key of the first candidate that added a layer
    for cand in _candidates(north, south, east, west, simplify_tolerance, min_area):
        if base and all(n in base for n in layers):
            break
        if cand["key"] == key:
            continue
        src = read_osm_cache(cand["key"]) or {}
        partial = (bool(src) and not city_cache_missing_height_source(src)
                   and city_cache_stale_buildings_only(src))
        if partial:   # its other layers are current: use them, refetch buildings
            if base:
                continue
            src = {k: v for k, v in src.items() if k not in ("buildings", "city_pipeline_version")}
        elif not _usable(src) or _is_poisoned_empty(
                src, cand["north"], cand["south"], cand["east"], cand["west"]):
            continue
        if not any(_is_fc(src.get(n)) for n in layers if n not in base):
            continue
        if cand.pop("legacy", False):
            write_osm_cache_params(cand["key"], cand)   # found by probing: record it
        derived = derive_city_payload(src, float(cand["tol"]), float(cand["min_area"]),
                                      north, south, east, west,
                                      float(simplify_tolerance), float(min_area))
        derived["cache_key"] = key
        clipped = _bbox4(cand["north"], cand["south"], cand["east"], cand["west"]) \
            != _bbox4(north, south, east, west)
        logger.info("OSM cache %s derived from %s (tol %s -> %s m, min_area %s -> %s m^2%s)",
                    key[:8], cand["key"][:8], cand["tol"], simplify_tolerance,
                    cand["min_area"], min_area, ", clipped" if clipped else "")
        if partial:
            return derived, "stale_buildings"   # the caller refetches buildings and writes
        if not base:
            base, status = derived, "derived"
        else:   # this candidate adds the layers the others lack
            for n in layers:
                if n not in base and _is_fc(derived.get(n)):
                    base[n] = derived[n]
        supplier = supplier or cand["key"]
    if supplier is None:
        return cached, status
    if write:
        write_osm_cache(key, base, _params(north, south, east, west, simplify_tolerance,
                                           min_area, derived_from=supplier))
    return base, status


def city_cache_state(north: float, south: float, east: float, west: float,
                     simplify_tolerance: float, min_area: float) -> tuple[str, bool, str | None]:
    """``(cache_key, cached, source_key)`` for ``/api/cities/cached``: whether a request
    at these settings is served without Overpass. ``cached`` is true when the
    request's own entry exists, or when an entry that :func:`lookup_city_layers`
    would derive it from does (finer or equal settings, same or enclosing bbox, the
    raw entry included); ``source_key`` is the entry used (the request's own key when
    exact). Reads no payload, so it does not check pipeline-version staleness."""
    key = osm_cache_key(north, south, east, west, simplify_tolerance, min_area)
    if (_gc.CACHE_ROOT / "osm" / f"{key}.json.gz").exists():
        return key, True, key
    cands = _candidates(north, south, east, west, simplify_tolerance, min_area)
    if cands:
        return key, True, cands[0]["key"]
    return key, False, None


def read_city_layers_any_tolerance(north: float, south: float, east: float, west: float,
                                   min_area: float = 5.0,
                                   panorama_heights="auto") -> tuple[dict, str | None]:
    """A cached city payload for this bbox, whatever tolerance it was
    fetched at: ``(payload, cache_key)``, or ``({}, None)``. Never fetches.

    For the raster readers (composite ``osm_*`` channels, ``/api/cities/raster``,
    enhance-heights), which do not depend on the simplification tolerance. They
    used to read the exact 0.5 m key; the Cities panel fetches at 3.0 m, and
    :func:`lookup_city_layers` only derives coarser from finer, so they found
    nothing and the channels came back as zeros (audit 2026-10-05).

    The best candidate (exact bbox first, then the smallest enclosing one) is
    clipped to the bbox and filtered at ``min_area``; it is not re-simplified.
    The payload has the survey heights applied (:func:`with_survey_heights`) and the
    Street View heights (:func:`with_panorama_heights`, ``panorama_heights``), so the
    raster readers see the same heights as the export.
    """
    # Looked up on the entry module at call time (a cycle otherwise), so the patches tests
    # put on ``city_data.with_survey_heights`` keep this read offline.
    from app.server.core.city import (
        city_data,  # lazy: cycle app.server.core.city.city_lookup|app.server.core.city
    )

    for cand in _candidates(north, south, east, west, _ANY_TOLERANCE_M, min_area):
        # Not _usable(): an older payload (e.g. without height sources) still
        # has the right geometry to rasterise, and the exact-key read this
        # replaces served it as well.
        src = read_osm_cache(cand["key"]) or {}
        if not any(_is_fc(src.get(n)) for n in ("buildings", "roads", "waterways", "walls")):
            continue
        tol = float(cand["tol"])
        if _bbox4(cand["north"], cand["south"], cand["east"], cand["west"]) \
                == _bbox4(north, south, east, west) and float(cand["min_area"]) == min_area:
            payload = src
        else:
            payload = derive_city_payload(src, tol, float(cand["min_area"]), north, south,
                                          east, west, tol, float(min_area))
        payload = city_data.with_survey_heights(with_low_default_heights(payload),
                                                north, south, east, west)
        return (city_data.with_panorama_heights(payload, north, south, east, west,
                                                panorama_heights),
                cand["key"])
    return {}, None
