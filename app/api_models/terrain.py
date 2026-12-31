"""Response models of the terrain fetch routes (``/api/terrain/dem``)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api_models.base import ApiModel, Number


class DemResponse(ApiModel):
    """``/api/terrain/dem`` (GET and POST): the projected elevation grid and how it was made.

    The route returns ``JSONResponse`` (a grid whose statistics are NaN must not be turned into
    ``null`` by re-serialising), so this model documents the body and is checked by a test.
    """

    dem_values_b64: str = Field(description="Little-endian float32 grid, row-major, base64; NaN marks projection padding.")
    dimensions: list[int] = Field(description="[rows, columns] of the grid after projection.")
    min_elevation: Number
    max_elevation: Number
    mean_elevation: Number
    bbox: list[Number | None] = Field(description="[west, south, east, north].")
    show_sat: bool
    sat_available: bool
    dem_id: str = Field(description="Handle of this exact grid; export asks for it instead of the cache key.")
    source_dimensions: list[int] | None = Field(None, description="Grid size before projection.")
    source_resolution: dict[str, Any] | None = Field(
        None, description="Native resolution of the source and samples across the box; maybe a finer_source.")
    source_note: str | None = None
    dem_empty: bool | None = Field(None, description="True when the source had no relief for the box.")
    dem_warning: str | None = None
    sat_values_b64: str | None = None
    sat_dimensions: list[int] | None = None
    from_cache: bool | None = None
