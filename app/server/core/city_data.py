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
import math
import threading

import numpy as np
import shapely

import geo2stl.cache as _gc
from app.server.config import COARSE_MIN_BUILDING_AREA_M2
from app.server.core.cache import osm_cache_key, read_osm_cache, write_osm_cache
from city2stl.cache_policy import (
    CITY_PIPELINE_VERSION,
    city_cache_missing_building_parts,
    city_cache_missing_height_source,
    city_cache_stale_layers,
)
from city2stl.fetch import FetchCancelled, OverpassUpstreamError, fetch_osm_data
from city2stl.height.service import enhance_city_data
from city2stl.height.survey_fill import fill_layer_heights, fillable
from city2stl.heights import apply_levels_heights, apply_low_default_heights
from city2stl.panorama_heights import apply_heights as _apply_panorama
from geo2stl.cache import list_osm_cache_params, write_osm_cache_params
from geo2stl.geo import M_PER_DEG_LAT, bbox_diagonal_km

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


class CityAreaTooLarge(ValueError):
    """City layers were requested for a bbox beyond CITY_LAYERS_MAX_DIAGONAL_KM."""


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

    Optional hooks, for the background fetch (``core/city_fetch_tasks.py``):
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

    from geo2stl.osm import require_current_data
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
        except Exception as exc:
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
    lidar (``city2stl.height.survey_fill.fill_layer_heights``: CNIG in Spain; REDIAM is
    not used for buildings since 2026-12-25), applied on read like :func:`with_low_default_heights`.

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
    from city2stl.height import survey_fill

    bbox = (north, south, east, west)
    feats = [f for name in survey_fill.FILL_LAYERS if _is_fc(payload.get(name))
             for f in payload[name].get("features") or []]
    base = _roof_key(bbox, feats) + tuple(n for n in survey_fill.FILL_LAYERS if n in payload)
    # The raster source is part of the key, so a replaced fetcher (tests) is not served a
    # stale fill: by identity in memory, by name on disk.
    fetch = survey_fill._fetch_default
    key = base + (id(fetch),)
    disk = ("survey", getattr(fetch, "__module__", ""), getattr(fetch, "__qualname__", "")) + base

    def compute():
        try:
            layers, stats = fill_layer_heights(payload, bbox)
        except Exception as exc:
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


#: ``roof_source`` values written by ``city2stl.roof_classifier.classify_roof_shapes``.
_CLASSIFIER_SOURCES = ("roof_model_gbm", "satellite_classify")
#: ``roofs.source`` of a negative entry: the classifier had no answer for this footprint.
_NEGATIVE_SOURCE = "skipped"
_ROOF_FIELDS = ("roof:shape", "roof:height", "roof_source", "roof_confidence")
_OFF_WORDS = {"off", "false", "0", "no", "none", "osm"}
_roof_memo: dict = {}


def roof_shapes_mode(value) -> str:
    """The roof-shape setting as ``"auto"`` or ``"off"``.

    Unset is ``"auto"`` (the default); a bool maps True -> auto, False -> off (the
    Sloped-roofs switch ``#cityRoofShapes`` is a checkbox); a string is off when it
    is one of off / false / 0 / no / none / osm, auto otherwise."""
    if value is None:
        return "auto"
    if isinstance(value, bool):
        return "auto" if value else "off"
    return "off" if str(value).strip().lower() in _OFF_WORDS else "auto"


# Below this horizontal scale a 10 m house prints under 2 mm (five 0.4 mm lines), too
# small for a gable or hip to read, so "auto" roof shapes are skipped (1:5000).
ROOF_MIN_MM_PER_M = 0.2


def roof_shapes_for_scale(value, mm_per_m: float) -> tuple[str, str | None]:
    """The roof-shape mode for a model at *mm_per_m*, and why it was turned off.

    ``(mode, reason)``: an "auto" request on a model finer than ``ROOF_MIN_MM_PER_M``
    becomes ``("off", reason)``; otherwise :func:`roof_shapes_mode` with no reason."""
    mode = roof_shapes_mode(value)
    if mode == "auto" and 0 < mm_per_m < ROOF_MIN_MM_PER_M:
        house_mm = 10 * mm_per_m
        return "off", (f"buildings too small for roof shapes at 1:{round(1000 / mm_per_m):,} "
                       f"(a 10 m house is {house_mm:.1f} mm; needs {ROOF_MIN_MM_PER_M:g} mm/m)")
    return mode, None


#: Smallest building area the Cities panel's min_area accepts (its default, m^2).
CITY_MIN_AREA_M2 = 5.0
#: In the coarse tier a building prints at least this wide (mm): its footprint is kept
#: when (this / mm_per_m)^2 m^2 or more.
COARSE_PRINT_MIN_MM = 1.0
#: ``coarse_min_area`` rounds down to a multiple of this (m^2), so dragging Max size
#: does not write a cache entry per pixel of scale.
COARSE_AREA_STEP_M2 = 10.0
_COARSE_LARGE_WORDS = frozenset({"large", "off", "false", "0", "no"})


def coarse_min_area(mm_per_m, coarse_buildings="print") -> float:
    """The smallest building footprint (m^2) the coarse tier keeps.

    ``"print"`` (default): buildings at least ``COARSE_PRINT_MIN_MM`` wide on the print,
    ``(1 mm / mm_per_m)^2`` rounded down to ``COARSE_AREA_STEP_M2``, clamped to
    ``CITY_MIN_AREA_M2`` .. ``COARSE_MIN_BUILDING_AREA_M2`` (Breckenridge at 1:14,865,
    0.0673 mm/m: 220 m^2). ``"large"``, or no known scale: ``COARSE_MIN_BUILDING_AREA_M2``
    (1200 m^2), the tier's fixed floor."""
    large = COARSE_MIN_BUILDING_AREA_M2
    if str(coarse_buildings or "print").strip().lower() in _COARSE_LARGE_WORDS:
        return large
    try:
        scale = float(mm_per_m)
    except (TypeError, ValueError):
        return large
    if not math.isfinite(scale) or scale <= 0:
        return large
    side_m = COARSE_PRINT_MIN_MM / scale
    area = math.floor(side_m * side_m / COARSE_AREA_STEP_M2) * COARSE_AREA_STEP_M2
    return float(min(large, max(CITY_MIN_AREA_M2, area)))


#: The "Built-up" layer (OSM landuse area fill) turns on by itself on models finer than this
#: (mm per ground metre, the roof-shape limit: 1:5000), where buildings are too small to
#: carry the settlement alone.
BUILTUP_AUTO_MM_PER_M = ROOF_MIN_MM_PER_M


def builtup_for_scale(layers_req, mm_per_m: float) -> bool:
    """Whether the Built-up layer is switched on for a model at *mm_per_m*: it is finer
    than ``BUILTUP_AUTO_MM_PER_M`` and the request does not set ``layers.builtup.enabled``
    either way (an explicit Off stays off)."""
    b = (layers_req or {}).get("builtup")
    if isinstance(b, dict) and "enabled" in b:
        return False
    return 0 < mm_per_m < BUILTUP_AUTO_MM_PER_M


def _roof_key(bbox: tuple, features: list) -> tuple:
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
    bbox = (north, south, east, west)
    key = _roof_key(bbox, features) + (_imagery_id(),)
    hit = _memoised(_roof_memo, key,
                    lambda: _add_imagery(fc, _classify_buildings(fc, bbox, progress), bbox))
    new_fc, stats = hit
    out = {**payload, "roof_shapes": stats}
    if new_fc is not None:
        out["buildings"] = new_fc
    return out


def _imagery_id() -> str:
    """Version and settings of the imagery pass, part of the memo key; "" when it cannot load."""
    try:
        from city2stl import roof_imagery
        return f"{roof_imagery.IMAGERY_VERSION}:{roof_imagery.settings_id()}"
    except Exception:  # noqa: BLE001 - imagery detail is optional
        return ""


def _add_imagery(fc: dict, hit: tuple, bbox: tuple) -> tuple[dict | None, dict]:
    """``hit`` (the classifier's ``(collection or None, stats)``) with the imagery pass
    (``city2stl.roof_imagery.apply``) run on its result; stats under ``"imagery"``.
    Never raises; with every imagery switch off the input comes back unchanged."""
    new_fc, stats = hit
    try:
        from city2stl import roof_imagery
        res, istats = roof_imagery.apply(new_fc or fc, bbox)
    except Exception as exc:  # noqa: BLE001 - imagery detail is optional
        return new_fc, {**stats, "imagery": {"reason": f"{type(exc).__name__}: {exc}"}}
    if res is None:
        return new_fc, {**stats, "imagery": istats} if istats.get("error") else stats
    return res, {**stats, "imagery": istats}


def _roof_untagged(feat) -> bool:
    """True when the classifier may set this feature's roof (same test as
    ``classify_roof_shapes``: no ``roof:shape``, or ``unknown``)."""
    shape = ((feat or {}).get("properties") or {}).get("roof:shape")
    return str(shape or "").strip().lower() in ("", "unknown")


def _tiles_settled(feat, roof_tiles) -> bool:
    """True when every footprint ring of *feat* reads from cached tiles alone (see
    ``city2stl.roof_tiles.ring_tiles_settled``); False for any geometry it cannot read."""
    geom = (feat or {}).get("geometry") or {}
    coords = geom.get("coordinates") or []
    if geom.get("type") == "Polygon":
        rings = [coords[0]] if coords else []
    elif geom.get("type") == "MultiPolygon":
        rings = [p[0] for p in coords if p]
    else:
        return True                     # the classifier skips non-polygons every time
    try:
        return all(roof_tiles.ring_tiles_settled(r) for r in rings)
    except Exception:                   # noqa: BLE001 - unsure means "not final"
        return False


def _classify_buildings(fc: dict, bbox: tuple, progress=None) -> tuple[dict | None, dict]:
    """``(classified collection or None, stats)``; never raises.

    Answers already in the on-disk roof cache (``city2stl.roof_cache``) are applied
    directly, and so are negative entries (``_NEGATIVE_SOURCE``: skipped before); only the rest
    go to the classifier, and its answers (and skips) are stored. The model checkpoint is
    loaded only when some building is unanswered.
    ``progress(done, total)`` counts the buildings actually classified."""
    feats = fc.get("features") or []
    stats: dict = {"mode": "auto", "total": len(feats), "classified": 0, "cached": 0,
                   "unchanged": 0, "skipped": 0, "by_shape": {}}
    try:
        from city2stl import roof_cache, roof_model
        from city2stl.roof_classifier import classify_roof_shapes

        try:
            model = roof_cache.model_id()
        except OSError:                     # no checkpoint file: load() says so (None)
            model = None
        if model is None and roof_model.load() is None:
            stats["reason"] = "no roof model checkpoint and no satellite image"
            return None, stats
        todo = [i for i, f in enumerate(feats) if _roof_untagged(f)]
        keys = {i: roof_cache.feature_key(feats[i], model) for i in todo}
        hits = roof_cache.lookup(sorted(set(keys.values())))
        miss = [i for i in todo if keys[i] not in hits]
        out = list(feats)
        if miss:
            # the checkpoint (4.6 s to read) is only needed when something is unanswered
            if roof_model.load() is None:
                stats["reason"] = "no roof model checkpoint and no satellite image"
                return None, stats
            res = classify_roof_shapes({**fc, "features": [feats[i] for i in miss]}, None,
                                       bbox, use_model=True, progress=progress)
            rows, answered = [], set()
            for i, f in zip(miss, res.get("features") or [], strict=True):
                out[i] = f
                p = (f or {}).get("properties") or {}
                if p.get("roof_source") in _CLASSIFIER_SOURCES:
                    rows.append((keys[i], p["roof:shape"], p.get("roof_confidence"),
                                 p["roof_source"]))
                    answered.add(i)
            # Negative entries: the buildings the classifier skipped, so the next build does
            # not run it for them again. A skip is final when the classifier answered some
            # building of the batch (tiles were reachable), or when the building's own tiles
            # are all on disk (roof_tiles.ring_tiles_settled: the model read it and declined).
            # Breckenridge's 7 untagged buildings were all declined with every tile cached,
            # so the old "at least one answered" rule re-ran them on every build. An outage
            # (tiles missing, nothing answered) still stores nothing.
            from city2stl import roof_tiles
            rows += [(keys[i], "", None, _NEGATIVE_SOURCE) for i in miss
                     if i not in answered and (answered or _tiles_settled(feats[i], roof_tiles))]
            roof_cache.store(rows)
        for i in todo:
            if keys[i] in hits and hits[keys[i]][2] != _NEGATIVE_SOURCE:
                shape, conf, source = hits[keys[i]]
                f = feats[i]
                out[i] = {**f, "properties": {**(f.get("properties") or {}), "roof:shape": shape,
                                              "roof_source": source, "roof_confidence": conf}}
    except Exception as exc:
        logger.warning("Roof classification skipped: %s", exc)
        stats["reason"] = f"error: {exc}"
        return None, stats
    by_shape: dict[str, int] = {}
    for i in todo:
        p = (out[i] or {}).get("properties") or {}
        if p.get("roof_source") in _CLASSIFIER_SOURCES:
            by_shape[p["roof:shape"]] = by_shape.get(p["roof:shape"], 0) + 1
    classified = sum(by_shape.values())
    stats.update(classified=classified, cached=len(todo) - len(miss),
                 unchanged=len(feats) - len(todo), skipped=len(todo) - classified,
                 by_shape=by_shape)
    if not classified:
        stats["reason"] = "the roof model measured no building (no tiles?)"
        return None, stats
    return {**fc, "features": out}, stats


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
    when ``write``); ``"stale_layers"`` (the entry - or a candidate's derived layers - minus
    its outdated layers, ``cache_policy.city_cache_stale_layers``, which the caller refetches); ``"stale"`` (the entry is outdated and
    nothing could be derived); ``"missing"``. Staleness rules are
    ``city2stl.cache_policy``'s, for the exact entry and every candidate alike.
    """
    key = osm_cache_key(north, south, east, west, simplify_tolerance, min_area)
    cached = read_osm_cache(key) or {}
    status = "exact" if cached else "missing"
    stale_layers = city_cache_stale_layers(cached) if cached else frozenset()
    if stale_layers and not city_cache_missing_height_source(cached):
        # Only these layers changed since this payload was written: keep the others, re-fetch them.
        logger.info("Re-fetching %s of an older OSM cache payload: %s", sorted(stale_layers), key)
        return ({k: v for k, v in cached.items()
                 if k not in stale_layers and k != "city_pipeline_version"}, "stale_layers")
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
        partial = (city_cache_stale_layers(src) if src and not city_cache_missing_height_source(src)
                   else frozenset())
        if partial:   # its other layers are current: use them, refetch the outdated ones
            if base:
                continue
            src = {k: v for k, v in src.items() if k not in partial and k != "city_pipeline_version"}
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
            return derived, "stale_layers"   # the caller refetches the outdated layers and writes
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
        payload = with_survey_heights(with_low_default_heights(payload), north, south, east, west)
        return (with_panorama_heights(payload, north, south, east, west, panorama_heights),
                cand["key"])
    return {}, None

