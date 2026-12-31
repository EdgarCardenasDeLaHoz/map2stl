"""OSM city layers for a bbox: cache first, fetch only what is missing.

The cache key is the bbox plus simplification settings, not the layer list, so a
payload cached for three layers used to be served as-is to a request for nine and
the extra layers silently never arrived. Here the missing layers are fetched and
merged into the cached payload instead.

Overpass is asked for the *raw* layers (:data:`RAW_TOLERANCE`, :data:`RAW_MIN_AREA`:
unsimplified, no area filter), stored under the raw key (:func:`raw_cache_key`).
The requested simplification tolerance and min_area are applied on read
(:func:`derive_city_payload`) and the result is written under the request's own key,
so changing either setting never refetches: a request is served from any cached entry
for the same or an enclosing bbox whose tolerance and min_area are no larger than the
requested ones (:func:`lookup_city_layers`; the raw entry always qualifies, and so
do entries written before this scheme under their own settings). Features are cut to
the requested bbox (those that intersect it, as an Overpass bbox query returns them),
buildings under the requested min_area are dropped, and buildings / waterways are
re-simplified at the requested tolerance: a few seconds of vectorised shapely instead
of minutes of Overpass. An entry *coarser* than the request is never used. Layers come
from several entries when one lacks some (a 3-layer entry plus the raw one); only
layers no entry has are fetched.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading

import geo2stl.cache as _gc
from app.server.core.city.city_lookup import (  # noqa: F401
    _ANY_TOLERANCE_M,
    _LEGACY_AREAS,
    _LEGACY_TOLS,
    _TOL_LAYERS,
    SUSPECT_EMPTY_MIN_DIAGONAL_KM,
    _bbox4,
    _bbox_area,
    _candidates,
    _is_fc,
    _is_poisoned_empty,
    _params,
    _serve_stale_or_raise,
    _stale_payload,
    _usable,
    _variants,
    city_cache_state,
    derive_city_payload,
    lookup_city_layers,
    read_city_layers_any_tolerance,
    with_low_default_heights,
)
from app.server.core.city.roof_shapes import (  # noqa: F401
    _CLASSIFIER_SOURCES,
    _NEGATIVE_SOURCE,
    _OFF_WORDS,
    _ROOF_FIELDS,
    BUILTUP_AUTO_MM_PER_M,
    CITY_MIN_AREA_M2,
    COARSE_AREA_STEP_M2,
    COARSE_PRINT_MIN_MM,
    ROOF_MIN_MM_PER_M,
    _add_imagery,
    _classify_buildings,
    _imagery_id,
    _roof_untagged,
    _tiles_settled,
    builtup_for_scale,
    coarse_min_area,
    roof_shapes_for_scale,
    roof_shapes_mode,
)
from app.server.core.storage.cache import osm_cache_key, read_osm_cache, write_osm_cache
from city2stl.cache_policy import (
    CITY_PIPELINE_VERSION,
)
from city2stl.fetch import FetchCancelled, OverpassUpstreamError, fetch_osm_data
from city2stl.height import survey_fill
from city2stl.height.service import enhance_city_data
from city2stl.height.survey_fill import fill_layer_heights, fillable
from city2stl.panorama_heights import apply_heights as _apply_panorama
from geo2stl.cache import list_osm_cache_params
from geo2stl.errors import TooLargeError
from geo2stl.geo import NSEW, bbox_diagonal_km
from geo2stl.osm import require_current_data

logger = logging.getLogger(__name__)

#: Largest bbox diagonal (km) served with city layers unless the caller overrides
#: (``allow_large``). Beyond it an OSM fetch takes minutes and most features print
#: below nozzle width; large regions are terrain + rivers (F-REGION, Region preset).
CITY_LAYERS_MAX_DIAGONAL_KM = 25.0


#: Settings the Overpass fetch runs at: no simplification, no area filter. What is
#: stored under :func:`raw_cache_key`; every request is derived from it on read.
RAW_TOLERANCE = 0.0
RAW_MIN_AREA = 0.0


def raw_cache_key(north: float, south: float, east: float, west: float) -> str:
    """Key of the raw (unsimplified, unfiltered) OSM entry for a bbox."""
    return osm_cache_key(north, south, east, west, RAW_TOLERANCE, RAW_MIN_AREA)


class CityAreaTooLarge(ValueError, TooLargeError):
    """City layers were requested for a bbox beyond CITY_LAYERS_MAX_DIAGONAL_KM."""

    http_status = 413


def check_city_area(north: float, south: float, east: float, west: float,
                    layers: list[str], allow_large: bool = False) -> None:
    """Raise :class:`CityAreaTooLarge` for city layers on a box > 25 km diagonal."""
    if not layers or allow_large:
        return
    diag = bbox_diagonal_km({"north": north, "south": south, "east": east, "west": west})
    if diag > CITY_LAYERS_MAX_DIAGONAL_KM:
        raise CityAreaTooLarge(
            f"City layers are limited to regions of {CITY_LAYERS_MAX_DIAGONAL_KM:.0f} km "
            f"diagonal; this one is {diag:.1f} km. Turn the city layers off (the Region "
            f"preset builds terrain with rivers and lakes), choose a smaller box, or set "
            f"allow_large_city to fetch anyway.")


def get_city_layers(north: float, south: float, east: float, west: float,
                    layers: list[str], simplify_tolerance: float = 0.5,
                    min_area: float = 5.0, *, progress=None, on_mirror=None,
                    should_cancel=None, allow_large: bool = False,
                    roof_shapes="auto", roof_progress=None,
                    panorama_heights="auto", refresh: bool = False) -> dict:
    """Return {layer: FeatureCollection, ...} for ``layers`` (plus whatever else is cached).

    Cached layers come from :func:`lookup_city_layers` (the exact entry, or ones
    derived from finer / enclosing entries); only layers none has are fetched, at the
    raw settings, stored under :func:`raw_cache_key`, and derived for this request.

    Optional hooks, for the background fetch (``core/city/city_fetch_tasks.py``):
    ``progress(layer, state)`` gets "cached" for layers served from disk, then
    "fetching" / "done" / "failed" from ``city2stl.fetch.fetch_osm_data``, and
    ``("heights", "fetching" | "done")`` around building-height enhancement;
    ``on_mirror(endpoint)`` names the Overpass mirror of each pass;
    ``should_cancel()`` is checked before each layer and before the height step
    (raises ``city2stl.fetch.FetchCancelled``). A cancelled fetch writes no cache.

    ``roof_shapes`` (``"auto"`` | ``"off"``, or a bool) is the roof setting: ``"auto"``
    classifies the untagged buildings' roofs on read, after the survey fill
    (:func:`with_roof_shapes`); ``"off"`` returns the payload exactly as before.
    ``roof_progress(done, total)`` reports that classification's progress.

    ``panorama_heights`` (``"auto"`` | ``"off"`` | report name(s)) is the Street View heights
    setting, applied last (:func:`with_panorama_heights`); stats in
    ``payload["panorama_heights"]``.

    ``refresh``: ignore every cached entry and fetch ``layers`` again from Overpass; the
    new data replaces this key's entry and the raw entry (a cache entry never expires on
    its own, and OSM keeps changing: the Albaicín gained 1,415 buildings and parts in a
    few weeks of 2026). Layers not asked for are dropped from the entry.

    Raises :class:`CityAreaTooLarge` when layers are asked for on a bbox over
    ``CITY_LAYERS_MAX_DIAGONAL_KM`` diagonal, unless ``allow_large``.
    """
    check_city_area(north, south, east, west, layers, allow_large)
    key = osm_cache_key(north, south, east, west, simplify_tolerance, min_area)
    if refresh:
        cached = {}
        logger.info("Refreshing OSM layers %s for %s", layers, key[:8])
    else:
        cached, _ = lookup_city_layers(north, south, east, west, layers,
                                       simplify_tolerance, min_area)

    missing = [name for name in layers if name not in cached]
    if progress:
        for name in layers:
            if name in cached:
                progress(name, "cached")
    if not missing:
        return with_panorama_heights(with_roof_shapes(
            with_survey_heights(with_low_default_heights(cached), north, south, east, west),
            north, south, east, west, roof_shapes, roof_progress),
            north, south, east, west, panorama_heights)

    logger.info("OSM layers %s not cached for %s; fetching", missing, key[:8])
    hooks = {k: v for k, v in (("progress", progress), ("on_mirror", on_mirror),
                               ("should_cancel", should_cancel)) if v}
    from contextlib import nullcontext

    try:
        # A refresh takes only current data: a lagging mirror's answer fails over.
        with require_current_data() if refresh else nullcontext():
            fetched = fetch_osm_data(north, south, east, west, missing, RAW_TOLERANCE,
                                     RAW_MIN_AREA, **hooks)
    except OverpassUpstreamError as exc:
        return _serve_stale_or_raise(exc, north, south, east, west, layers,
                                     simplify_tolerance, min_area, key)
    except RuntimeError as exc:
        if "Overpass" not in str(exc):
            raise
        return _serve_stale_or_raise(exc, north, south, east, west, layers,
                                     simplify_tolerance, min_area, key)
    if "buildings" in fetched:
        if should_cancel and should_cancel():
            raise FetchCancelled("City fetch cancelled")
        if progress:
            progress("heights", "fetching")
        try:
            fetched = enhance_city_data(fetched, north, south, east, west)
        except Exception as exc:  # noqa: BLE001 reason: optional enrichment; the layers are complete without it, skip is logged
            logger.warning("City height auto-enhancement skipped: %s", exc)
        if progress:
            progress("heights", "done")

    ok = not any("error" in v for v in fetched.values() if isinstance(v, dict))
    if refresh and not ok:
        # A layer no current mirror could serve keeps its cached copy (nothing is written).
        old, _ = lookup_city_layers(north, south, east, west, layers, simplify_tolerance,
                                    min_area, write=False)
        failed = [n for n, v in fetched.items() if isinstance(v, dict) and "error" in v]
        logger.warning("OSM refresh failed for %s; serving the cached copy", failed)
        cached = {k: v for k, v in old.items() if k in failed}
        fetched = {k: v for k, v in fetched.items() if k not in failed}
    if ok:
        _write_raw(fetched, north, south, east, west)
    served = derive_city_payload(fetched, RAW_TOLERANCE, RAW_MIN_AREA, north, south, east, west,
                                 float(simplify_tolerance), float(min_area))
    result = {**cached, **served, "cache_key": key}
    result.setdefault("city_pipeline_version", CITY_PIPELINE_VERSION)
    if ok:
        write_osm_cache(key, result, _params(north, south, east, west,
                                             simplify_tolerance, min_area))
    if refresh and fetched:
        _refresh_entries_within(fetched, north, south, east, west,
                                skip={key, raw_cache_key(north, south, east, west)})
    return with_panorama_heights(with_roof_shapes(
        with_survey_heights(with_low_default_heights(result), north, south, east, west),
        north, south, east, west, roof_shapes, roof_progress),
        north, south, east, west, panorama_heights)


def with_panorama_heights(payload: dict, north: float, south: float, east: float,
                          west: float, mode="auto") -> dict:
    """``payload`` with the Street View (skyline report) and photo-solve heights on its
    ``buildings`` (``city2stl.panorama_heights.apply_heights``), applied on read after the
    survey fill and the roofs, like :func:`with_survey_heights` (no cache version bump).

    One code path for the preview (``/api/cities``), the raster readers
    (:func:`read_city_layers_any_tolerance`) and the export (``city_model_task`` calls it
    again after merging the client's edited layer). ``mode``: ``"auto"`` (default) finds the
    newest report of each region whose footprints cover the bbox, plus the photo readings;
    ``"off"`` removes heights a client copy carried; a report name (or list) uses exactly
    those. Rules: tiers corroborated / single / photo, IoU >= 0.5, never over a tag,
    levels, landmark, survey, lidar or user height (``KEEP_SOURCES``). Each changed building
    has ``height_source`` ``panorama_<tier>`` / ``photo_solve``, ``height_tier``,
    ``height_report`` and the previous ``height_prev_m`` / ``height_prev_source``.

    The stats go in ``payload["panorama_heights"]``: ``mode``, ``buildings`` (changed),
    ``reports`` ([{name, region, generated_at, rows, rows_in_bbox, applied}]), ``photo``,
    ``rows`` / ``applied`` / ``skipped`` / ``by_report``, ``error`` when a named report is
    missing. Absent when the payload has no buildings. Failures leave the payload as it was;
    the payload passed in is not mutated."""
    if not isinstance(payload, dict) or not _is_fc(payload.get("buildings")):
        return payload
    try:
        fc, stats = _apply_panorama(payload["buildings"], (north, south, east, west), mode)
    except Exception as exc:  # noqa: BLE001 - extra heights must not fail a city read
        logger.warning("Panorama heights skipped: %s", exc)
        return {**payload, "panorama_heights": {"mode": str(mode), "buildings": 0,
                                                "reports": [], "error": str(exc)}}
    if stats["buildings"]:
        logger.info("Panorama heights: %d buildings from %s", stats["buildings"],
                    [r["name"] for r in stats["reports"] if r["applied"]])
    return {**payload, "buildings": fc, "panorama_heights": stats}


def _entries_within(north, south, east, west) -> list[dict]:
    """Cached entries (params with ``key``) for this bbox or a bbox inside it, any settings.

    Entries recorded with params, plus legacy entries found by probing this exact bbox at
    the old fixed tolerances and areas (as :func:`_candidates` does)."""
    n, s, e, w = _bbox4(north, south, east, west)
    found: dict[str, dict] = {}
    for m in list_osm_cache_params():
        try:
            mn, ms, me, mw = _bbox4(m["north"], m["south"], m["east"], m["west"])
            inside = mn <= n and ms >= s and me <= e and mw >= w
            float(m["tol"]), float(m["min_area"])
        except (KeyError, TypeError, ValueError):
            continue
        if inside:
            found[m["key"]] = m
    osm_dir = _gc.CACHE_ROOT / "osm"
    for t in _LEGACY_TOLS:
        for a in _LEGACY_AREAS:
            for tv in _variants(t):
                for av in _variants(a):
                    k = osm_cache_key(north, south, east, west, tv, av)
                    if k not in found and (osm_dir / f"{k}.json.gz").exists():
                        found[k] = {**_params(n, s, e, w, float(t), float(a)), "key": k}
    return list(found.values())


def _refresh_entries_within(fresh: dict, north, south, east, west, skip: set) -> int:
    """After a refresh, rewrite ``fresh``'s layers (raw settings) in every other cached entry
    for this bbox or one inside it, at that entry's own tolerance and min area; the entry's
    other layers stay. Returns how many entries were rewritten.

    A refresh used to update only the requested tolerance's entry and the raw one, so the
    entry the app reads (3.0 m, :func:`read_city_layers_any_tolerance`) kept the old
    buildings (Cartagena, 2026-12-24). Entries for a larger bbox are left: a smaller fetch
    cannot rebuild them. Nothing is deleted.
    """
    layers = {k: v for k, v in fresh.items() if _is_fc(v) and "error" not in v}
    if not layers:
        return 0
    n_done = 0
    for m in _entries_within(north, south, east, west):
        if m["key"] in skip:
            continue
        old = read_osm_cache(m["key"])
        if not old:
            continue
        mine = {k: v for k, v in layers.items() if k in old}   # only layers it already had
        if not mine:
            continue
        derived = derive_city_payload(mine, RAW_TOLERANCE, RAW_MIN_AREA,
                                      m["north"], m["south"], m["east"], m["west"],
                                      float(m["tol"]), float(m["min_area"]))
        new = {**old, **{k: derived[k] for k in mine}, "cache_key": m["key"]}
        new.setdefault("city_pipeline_version", CITY_PIPELINE_VERSION)
        params = {k: v for k, v in m.items() if k != "key"}
        write_osm_cache(m["key"], new, params)
        n_done += 1
        logger.info("OSM refresh also updated %s (tol %s, min_area %s): %s",
                    m["key"][:8], m["tol"], m["min_area"], sorted(mine))
    return n_done


def _write_raw(fetched: dict, north, south, east, west) -> None:
    """Store freshly fetched raw layers under the raw key, merged into a current raw
    entry's other layers (an outdated one is replaced)."""
    raw_key = raw_cache_key(north, south, east, west)
    base = read_osm_cache(raw_key) or {}
    if not _usable(base) or _is_poisoned_empty(base, north, south, east, west):
        base = {}
    raw = {**base, **fetched, "cache_key": raw_key}
    raw.setdefault("city_pipeline_version", CITY_PIPELINE_VERSION)
    write_osm_cache(raw_key, raw, _params(north, south, east, west,
                                          RAW_TOLERANCE, RAW_MIN_AREA))


def with_survey_heights(payload: dict, north: float, south: float, east: float,
                        west: float) -> dict:
    """``payload`` with its fallback-height features measured from validated survey
    lidar (``city2stl.height.survey_fill.fill_layer_heights``: CNIG in Spain, REDIAM
    as the fallback in Andalucía), applied on read like :func:`with_low_default_heights`.

    Fills ``buildings`` and the landmark layers (``towers``, ``churches``,
    ``fortifications``, ``walls``): features on ``default``, and a bare 10.0 m
    ``osm_tag`` (``survey_fill.fillable``). The fill stats go in
    ``payload["survey_fill"]`` (``filled``, ``defaults``, ``unmeasured``, ``by_source``,
    per-layer ``layers``, ``skipped`` / ``error`` when it could not run), so a failed fill
    is visible; they are absent when no fill was tried.

    So a city cached before the fill, or a ruin the low-default rule just put back
    on ``default``, is measured without a refetch. Every reader of the cached payload
    runs it (:func:`get_city_layers`, :func:`read_city_layers_any_tolerance`, the
    pre-flight): the first read of a covered city fetches the survey raster once
    (disk-cached after), outside a covered region it costs nothing. Failures leave
    the payload as it was. The payload passed in is not mutated."""
    if not isinstance(payload, dict):
        return payload

    bbox = (north, south, east, west)
    feats = [f for name in survey_fill.FILL_LAYERS if _is_fc(payload.get(name))
             for f in payload[name].get("features") or []]
    base = _roof_key(bbox, feats) + tuple(n for n in survey_fill.FILL_LAYERS if n in payload)
    # The raster source is part of the key, so a replaced fetcher (tests) is not served a
    # stale fill: by identity in memory, by name on disk.
    fetch = survey_fill.fetch_default
    key = base + (id(fetch),)
    disk = ("survey", getattr(fetch, "__module__", ""), getattr(fetch, "__qualname__", "")) + base

    def compute():
        try:
            layers, stats = fill_layer_heights(payload, bbox)
        except Exception as exc:  # noqa: BLE001 reason: optional enrichment; nothing is cached on failure, so the next read retries
            logger.warning("Survey height fill skipped: %s", exc)
            return None
        if not stats:
            return None
        return {n: layers[n] for n in survey_fill.FILL_LAYERS if n in layers}, stats

    # A failed fill (no stats, or an ``error``) is not kept: the next read tries again.
    hit = _memoised(_survey_memo, key, compute,
                    keep=lambda v: v is not None and "error" not in v[1],
                    disk=disk)
    if hit is None:
        return payload
    changed, stats = hit
    return {**payload, **changed, "survey_fill": stats}


#: Last :func:`with_survey_heights` results, keyed like the roof memo: the fill measures
#: every fallback footprint against the survey raster (Granada Alhambra cut: 27 s of a
#: 56 s read, 2026-12-23), and every reader of the payload runs it.
_survey_memo: dict = {}
_MEMO_SIZE = 3
_memo_locks: dict = {}
_memo_guard = threading.Lock()


def _memoised(memo: dict, key: tuple, compute, keep=lambda v: True, disk: tuple | None = None,
              disk_keep=None):
    """``memo[key]``, computing it once with ``compute()`` when missing. Concurrent callers
    with the same key wait for the first one's result instead of repeating it (two city
    jobs for one cut each read the layers at the same moment). A result ``keep`` refuses is
    returned but not stored. Keeps :data:`_MEMO_SIZE` entries, oldest dropped first.

    With ``disk`` (a JSON-able key), a kept result is also written to the
    :data:`ON_READ_NAMESPACE` disk cache and read back from it on a memory miss, so the
    first read after a server restart does not redo the work; ``disk_keep`` (default
    ``keep``) decides what goes to disk. The value must be JSON (tuples come back as lists)."""
    hit = memo.get(key, _MISSING)
    if hit is not _MISSING:
        return hit
    with _memo_guard:
        lock = _memo_locks.setdefault((id(memo), key), threading.Lock())
    with lock:
        hit = memo.get(key, _MISSING)
        if hit is _MISSING:
            dkey = (_gc.json_cache_key(ON_READ_NAMESPACE, ON_READ_VERSION, *disk)
                    if disk is not None else None)
            stored = _gc.read_json_cache(ON_READ_NAMESPACE, dkey) if dkey else None
            if stored is not None:
                hit = tuple(stored)
            else:
                hit = compute()
                if dkey and (disk_keep or keep)(hit):
                    _gc.write_json_cache(ON_READ_NAMESPACE, dkey, hit)
            if keep(hit):
                memo[key] = hit
                while len(memo) > _MEMO_SIZE:
                    memo.pop(next(iter(memo)))
    with _memo_guard:
        _memo_locks.pop((id(memo), key), None)
    return hit


_MISSING = object()
#: Disk namespace of the survey fill on read (roof shapes need none: ``city2stl.roof_cache``
#: already keeps each footprint's answer); TTL in ``geo2stl.cache.NAMESPACE_TTL``. Bump
#: :data:`ON_READ_VERSION` when the fill changes its output for the same footprints.
ON_READ_NAMESPACE = "city_onread"
ON_READ_VERSION = 1


_roof_memo: dict = {}
def _roof_key(bbox: NSEW, features: list) -> tuple:
    """Memo key for :func:`with_roof_shapes`: bbox, and every footprint's geometry and
    properties. The memo returns the whole classified collection, so a key of geometry and
    ``roof:shape`` alone handed back stale heights and tags when only those had changed."""
    h = hashlib.sha1()
    for f in features:
        f = f or {}
        h.update(json.dumps((f.get("geometry"), f.get("properties") or {}),
                            separators=(",", ":"), sort_keys=True, default=str).encode())
    return (tuple(round(v, 6) for v in bbox), len(features), h.hexdigest())


def with_roof_shapes(payload: dict, north: float, south: float, east: float,
                     west: float, mode="auto", progress=None) -> dict:
    """``payload`` with the ``roof:shape`` of its untagged ``buildings`` classified
    (``city2stl.roof_classifier.classify_roof_shapes``), applied on read after the
    survey fill, like :func:`with_survey_heights` (so no cache version bump).

    ``mode`` is :func:`roof_shapes_mode`'s: ``"off"`` returns ``payload`` itself, nothing
    imported or fetched. A tagged ``roof:shape`` is never overwritten. Classified
    features carry ``roof_source`` (``roof_model_gbm`` / ``satellite_classify``) and
    ``roof_confidence``. The stats go in ``payload["roof_shapes"]``: ``mode``, ``total``,
    ``classified``, ``unchanged`` (already tagged), ``skipped``, ``by_shape`` (histogram of
    the classified), ``cached`` (how many of the classified came from the on-disk roof
    cache), and ``reason`` when nothing could be classified.

    The classifier reads the trained checkpoint's own zoom-18 tiles (disk-cached), so it
    needs no image from the caller; with no checkpoint or no tiles it skips quietly with a
    ``reason``, never raising. Each answer is stored per footprint on disk
    (``city2stl.roof_cache``), so only footprints never seen before are classified (about
    11 ms each); the last results are also kept in memory per bbox and footprint set.
    ``progress(done, total)`` reports the classifier's progress over the uncached
    buildings. After the classifier, ``city2stl.roof_imagery.apply`` may add ridge
    direction, hips and courtyards read from the same tiles (only the switches that
    measured out as winners; stats in ``payload["roof_shapes"]["imagery"]``).
    The payload passed in is not mutated."""
    if roof_shapes_mode(mode) == "off" or not isinstance(payload, dict):
        return payload
    fc = payload.get("buildings")
    features = fc.get("features") if _is_fc(fc) else None
    if not features:
        return payload
    bbox: NSEW = (north, south, east, west)
    key = _roof_key(bbox, features) + (_imagery_id(),)
    hit = _memoised(_roof_memo, key,
                    lambda: _add_imagery(fc, _classify_buildings(fc, bbox, progress), bbox))
    new_fc, stats = hit
    out = {**payload, "roof_shapes": stats}
    if new_fc is not None:
        out["buildings"] = new_fc
    return out



_HEIGHT_KEYS = ("height_m", "height_source", "survey_source")


def _geom_key(feat) -> str:
    return json.dumps((feat or {}).get("geometry"), sort_keys=True, separators=(",", ":"))


def merge_layer_data(layers: dict, layer_data: dict | None, enabled=None) -> dict:
    """``layers`` with the client's ``layer_data`` collections merged onto them (a new dict).

    A client collection (the Buildings panel's edited layer, ``building-heights.js::
    buildingsWithOverrides``) used to replace the server's layer, dropping the survey
    heights the server filled (:func:`with_survey_heights`) when the client's copy
    predates them. Now the client's features and properties win, except a feature whose
    height is still a fallback (``survey_fill.fillable``, not a ``user_override``) takes
    the server's ``survey`` height when the server's matching feature has one. Features
    match by position when the collections line up (same length, same geometry at each
    index), else by geometry; a client feature with no match is kept as sent. Layers not
    in ``enabled`` (when given) are skipped; a layer the server does not have is the
    client's as it is."""
    out = dict(layers)
    for name, client in (layer_data or {}).items():
        if enabled is not None and name not in enabled:
            continue
        server = layers.get(name)
        if not (_is_fc(client) and _is_fc(server)):
            out[name] = client
            continue
        cf, sf = client.get("features") or [], server.get("features") or []
        aligned = len(cf) == len(sf) and all(
            (a or {}).get("geometry") == (b or {}).get("geometry") for a, b in zip(cf, sf, strict=True))
        by_geom = None if aligned else {_geom_key(f): f for f in sf}
        merged = []
        for i, feat in enumerate(cf):
            match = sf[i] if aligned else by_geom.get(_geom_key(feat))
            props = feat.get("properties") or {}
            sprops = (match or {}).get("properties") or {}
            if (match is not None and fillable(props) and sprops.get("height_source") == "survey"):
                props = {**props, **{k: sprops[k] for k in _HEIGHT_KEYS if k in sprops}}
                feat = {**feat, "properties": props}
            if (match is not None and sprops.get("roof_source") in _CLASSIFIER_SOURCES
                    and str(props.get("roof:shape") or "").strip().lower() in ("", "unknown")):
                # The client has no explicit roof: keep the shape the server classified.
                keep = {k: sprops[k] for k in _ROOF_FIELDS if k in sprops
                        and not (k == "roof:height" and props.get(k))}
                feat = {**feat, "properties": {**props, **keep}}
            merged.append(feat)
        out[name] = {**client, "features": merged}
    return out
