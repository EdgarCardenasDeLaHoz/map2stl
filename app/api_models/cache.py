"""Response models of ``/api/cache/*``."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class CacheRecentFile(ApiModel):
    name: str
    size_kb: Number
    age_minutes: Number


class CacheDirInfo(ApiModel):
    path: str
    file_count: int
    size_mb: Number
    recent_files: list[CacheRecentFile]


class CacheStatus(ApiModel):
    """``GET /api/cache``: the Earth Engine cache folders plus ``registry``, one row per declared cache."""

    status: str
    total_cached_files: int
    total_size_mb: Number
    max_files: int
    caches: list[CacheDirInfo]
    last_clear: Number | None = None
    clear_interval_hours: Number
    registry: Any


class CacheCleared(ApiModel):
    """``DELETE /api/cache``."""

    status: str
    cleared: list[dict[str, Any]]


class RegionCacheCleared(ApiModel):
    """``DELETE /api/cache/region``."""

    status: str
    files_deleted: int
    by_namespace: dict[str, int]
    skipped_no_bbox: Any


class CachePruned(ApiModel):
    """``POST /api/cache/prune``: per namespace, what a dry run would remove or a real run did."""

    status: str
    dry_run: bool
    by_namespace: dict[str, Any]
