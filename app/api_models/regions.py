"""Response models of ``/api/regions/*``: saved regions, their notes, settings and landmark overrides.

Field order is the order the routes emit today (the group test compares raw response bytes).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.api_models.base import ApiModel, Number


class RegionParams(ApiModel):
    """Rendering and export parameters stored with a region (columns of the ``regions`` table)."""

    dim: int | None = None
    depth_scale: Number | None = None
    water_scale: Number | None = None
    height: Number | None = None
    base: Number | None = None
    subtract_water: bool | None = None
    sat_scale: Number | None = None


class Region(ApiModel):
    """One row of ``GET /api/regions``."""

    name: str
    label: str | None = None
    description: str | None = None
    north: Number
    south: Number
    east: Number
    west: Number
    notes: str | None = None
    tags: list[str] = Field(default_factory=list)
    tags_auto: list[str] = Field(default_factory=list)
    tags_removed: list[str] = Field(default_factory=list)
    parameters: RegionParams


class RegionList(ApiModel):
    """``GET /api/regions``."""

    regions: list[Region]


class RegionSaved(ApiModel):
    """``POST /api/regions`` (201) and ``PUT /api/regions/{region}``: the saved region as sent, tags resolved."""

    north: Number
    south: Number
    east: Number
    west: Number
    name: str
    description: str | None = None
    label: str | None = None
    parameters: RegionParams | None = None
    tags: list[str] = Field(default_factory=list)
    tags_auto: list[str] = Field(default_factory=list)
    tags_removed: list[str] = Field(default_factory=list)


class RegionNotes(ApiModel):
    """``GET /api/regions/{region}/notes``."""

    name: str
    notes: str


class RegionNotesSaved(ApiModel):
    """``PUT /api/regions/{region}/notes``."""

    status: str
    name: str
    notes: str


class RegionDeleted(ApiModel):
    """``DELETE /api/regions/{region}``."""

    status: str
    name: str


class RegionSettings(ApiModel):
    """``GET /api/regions/{region}/settings``: the saved blob (grouped, or the legacy flat form)."""

    name: str
    settings: dict[str, Any]
    note: str | None = Field(None, description="Set when a stored DEM source no longer exists and was replaced.")


class RegionSettingsSaved(ApiModel):
    """``PUT /api/regions/{region}/settings``."""

    status: str
    name: str
    settings: dict[str, Any]


class LandmarkList(ApiModel):
    """``GET /api/regions/{region}/landmarks``: stored overrides by OSM id."""

    name: str
    overrides: dict[str, dict[str, Any]]


class LandmarkPartPatches(ApiModel):
    """``GET /api/regions/{region}/landmark-parts``: per-part tag patches by part OSM id."""

    name: str
    patches: dict[str, dict[str, Any]]


class LandmarkSaved(ApiModel):
    """``PUT /api/regions/{region}/landmarks/{osm_id}``."""

    status: str
    name: str
    osm_id: str
    override: dict[str, Any]


class LandmarkDeleted(ApiModel):
    """``DELETE /api/regions/{region}/landmarks/{osm_id}``."""

    status: str
    name: str
    osm_id: str


class PrintedFile(ApiModel):
    name: str
    kind: str
    mtime: Number
    size_mm: list[Number] | None = None


class PrintedRegion(ApiModel):
    files: list[PrintedFile]
    primary: str


class PrintedModels(ApiModel):
    """``GET /api/regions/printed``: printed model files matched to region names."""

    status: Literal["scanning", "done"] = Field(description="'scanning' while the first scan runs, then 'done'.")
    regions: dict[str, PrintedRegion]
    unmatched: list[str]


class DetectSkiStarted(ApiModel):
    """``POST /api/regions/detect-ski``."""

    task_id: str


class DetectSkiStatus(ApiModel):
    """``GET /api/regions/detect-ski/status/{task_id}``."""

    task_id: str
    status: str
    progress: Number | None = None
    checked: int = 0
    total: int = 0
    found: int = 0
    skipped: int = 0
    message: str | None = None
    error: str | None = None
    alive: bool = False
