"""Roof-shape classification on read: the setting, the scale limits and the classifier pass.

Holds the helpers ``with_roof_shapes`` (in ``city_data``) calls; the memo stays there."""

from __future__ import annotations

import logging
import math

from app.server.config import COARSE_MIN_BUILDING_AREA_M2
from geo2stl.geo import NSEW

logger = logging.getLogger(__name__)

#: ``roof_source`` values written by ``city2stl.roof_classifier.classify_roof_shapes``.
_CLASSIFIER_SOURCES = ("roof_model_gbm", "satellite_classify")
#: ``roofs.source`` of a negative entry: the classifier had no answer for this footprint.
_NEGATIVE_SOURCE = "skipped"
_ROOF_FIELDS = ("roof:shape", "roof:height", "roof_source", "roof_confidence")
_OFF_WORDS = {"off", "false", "0", "no", "none", "osm"}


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


def _imagery_id() -> str:
    """Version and settings of the imagery pass, part of the memo key; "" when it cannot load."""
    try:
        from city2stl import roof_imagery  # lazy: optional city2stl
        return f"{roof_imagery.IMAGERY_VERSION}:{roof_imagery.settings_id()}"
    except Exception:  # noqa: BLE001 - imagery detail is optional
        return ""


def _add_imagery(fc: dict, hit: tuple, bbox: NSEW) -> tuple[dict | None, dict]:
    """``hit`` (the classifier's ``(collection or None, stats)``) with the imagery pass
    (``city2stl.roof_imagery.apply``) run on its result; stats under ``"imagery"``.
    Never raises; with every imagery switch off the input comes back unchanged."""
    new_fc, stats = hit
    try:
        from city2stl import roof_imagery  # lazy: optional city2stl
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


def _classify_buildings(fc: dict, bbox: NSEW, progress=None) -> tuple[dict | None, dict]:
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
        from city2stl import roof_cache, roof_model  # lazy: optional city2stl
        from city2stl.roof_classifier import (
            classify_roof_shapes,  # lazy: optional city2stl.roof_classifier
        )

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
            from city2stl import roof_tiles  # lazy: optional city2stl
            rows += [(keys[i], "", None, _NEGATIVE_SOURCE) for i in miss
                     if i not in answered and (answered or _tiles_settled(feats[i], roof_tiles))]
            roof_cache.store(rows)
        for i in todo:
            if keys[i] in hits and hits[keys[i]][2] != _NEGATIVE_SOURCE:
                shape, conf, source = hits[keys[i]]
                f = feats[i]
                out[i] = {**f, "properties": {**(f.get("properties") or {}), "roof:shape": shape,
                                              "roof_source": source, "roof_confidence": conf}}
    except Exception as exc:  # noqa: BLE001 reason: optional classifier; the skip and its cause are reported in stats["reason"]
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
