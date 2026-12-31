"""Response models of ``/api/photo/*`` (the Photo solve page). The solver results are free-form
(``tools/photo_label``): only the fields the page relies on are typed, the rest are extras."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api_models.base import ApiModel, Number


class PhotoRegion(ApiModel):
    id: str
    label: str
    photos: int
    view: Any = None


class PhotoRegionList(ApiModel):
    """``GET /api/photo/regions``."""

    regions: list[PhotoRegion]


class PhotoEntry(ApiModel):
    """One stored photo with its pair count and solve state."""

    path: str
    pairs: int
    solved: bool
    rms_px: Number | None = None
    camera_source: str | None = None


class PhotoList(ApiModel):
    """``GET /api/photo/regions/{region}/photos``."""

    photos: list[PhotoEntry]


class PhotoAdded(ApiModel):
    """``POST /api/photo/regions/{region}/photos`` and ``/commons/add``: the new listing entry."""

    path: str
    w: int
    h: int
    pairs: int
    solved: bool


class PhotoResult(ApiModel):
    """A solver result (``labels``, ``flag``, ``solve``, ``project``, ``screen``, ``heights``): free-form."""


class Footprints(ApiModel):
    """``GET /api/photo/regions/{region}/footprints``."""

    features: list[Any]
    total: int


class HeightsSaved(ApiModel):
    """``POST /api/photo/regions/{region}/heights``."""

    ok: bool
    saved: int
    source: str
    path: str


class PhotoJob(ApiModel):
    """A photo background job (``register``, ``commons``): the job snapshot plus its result."""

    task_id: str
    status: str
    progress: int
    message: str
    error: str | None = None
    alive: bool
    elapsed_s: Number
    idle_s: Number
    result: Any = Field(None, description="The finished job's payload; null until done.")
