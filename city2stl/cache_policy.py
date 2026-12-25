"""Predicates for OSM cache staleness and enrichment checks."""

from __future__ import annotations

from typing import Any

# 3: building parts and their outlines are no longer dissolved together.
# 4: buildings carry osm_id, name, building, amenity, historic, tourism (landmarks).
# 5: named / historic buildings and towers are not dissolved into their neighbours
#    (city2stl.heights.keeps_own_footprint).
# 6: waterways leave out culverted / covered / underground stretches (fetch.is_underground_water),
#    e.g. the vaulted Darro under Plaza Nueva in Granada.
CITY_PIPELINE_VERSION = 6
#: Payload version -> the layers that are outdated in it. Re-fetching those layers brings the
#: payload up to date; its other cached layers are still good.
STALE_LAYERS_BY_VERSION: dict[int, frozenset[str]] = {
    3: frozenset({"buildings", "waterways"}),
    4: frozenset({"buildings", "waterways"}),
    5: frozenset({"waterways"}),
}


def building_features(payload: dict[str, Any]) -> list[dict[str, Any]]:
    buildings = payload.get("buildings") or {}
    features = buildings.get("features") or []
    return features if isinstance(features, list) else []


def city_cache_missing_height_source(payload: dict[str, Any]) -> bool:
    """Detect older cached city payloads created before height_source existed."""
    features = building_features(payload)
    if not features:
        return False
    return any("height_source" not in (feat.get("properties") or {}) for feat in features)


def city_cache_missing_building_parts(payload: dict[str, Any]) -> bool:
    """Detect cached payloads written before building-part reconstruction was enabled."""
    version = int(payload.get("city_pipeline_version") or 0)
    if version < CITY_PIPELINE_VERSION:
        return True
    # Versioned payloads are authoritative.
    return False


def city_cache_stale_layers(payload: dict[str, Any]) -> frozenset[str]:
    """The layers to re-fetch for a payload that is otherwise current (empty: none, or the
    whole payload is outdated - :func:`city_cache_missing_building_parts` decides that)."""
    return STALE_LAYERS_BY_VERSION.get(int(payload.get("city_pipeline_version") or 0), frozenset())
