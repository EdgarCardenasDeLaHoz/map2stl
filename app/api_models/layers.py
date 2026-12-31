"""Response models of ``/api/layers/mesh/*`` (STL/OBJ import and manual registration)."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class MeshUploaded(ApiModel):
    """``POST /api/layers/mesh/upload``."""

    upload_id: str
    filename: str | None = None
    size_bytes: int
    format: str


class MeshHeightmap(ApiModel):
    """A mesh rasterised to a heightmap for a bbox (``mesh_*_b64``: float32 values and a 0/1 mask)."""

    mesh_values_b64: str
    mesh_mask_b64: str
    dimensions: list[int]
    min_elevation: Number
    max_elevation: Number
    valid_pct: Number
    bbox: list[Number]


class MeshRegistered(ApiModel):
    """``.../register``: the heightmap warped onto the reference canvas by the fitted affine."""

    mesh_values_b64: str
    mesh_mask_b64: str
    dimensions: list[int]
    min_elevation: Number
    max_elevation: Number
    rms_residual_px: Number
    per_pair_residuals_px: list[Number]
    affine: list[Number]


class MeshDeleted(ApiModel):
    deleted: str


class MeshAutoRegistered(ApiModel):
    """``.../auto-register``: always 200; ``status`` says what happened. ``region`` is set on success."""

    status: str
    city_name: str | None = None
    bbox: Any = None
    confidence: Number | None = None
    footprint_iou: Number | None = None
    rmse_m: Number | None = None
    scores: Any = None
    report_url: str | None = None
    report_dir: str | None = None
    region: Any = None


class MeshLibraryFile(ApiModel):
    rel_path: str
    filename: str
    size_bytes: int
    location: Any = None


class MeshLibraryCity(ApiModel):
    city: str
    files: list[MeshLibraryFile]


class MeshLibrary(ApiModel):
    """``GET /api/layers/mesh/library``: ``configured`` is false (with ``note``) when there is no library."""

    cities: list[MeshLibraryCity]
    configured: bool
    note: str | None = None


class MeshLocationUpdated(ApiModel):
    updated: Any
