"""Response models of the terrain fetch routes (``/api/terrain/dem``)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from app.api_models.base import ApiModel, Number

#: Every projection id the server's raster code renders (``geo2stl.projections.project_coordinates``).
ProjectionId = Literal["none", "cosine", "mercator", "equal_area", "equidistant", "lambert",
                       "sinusoidal", "miller", "gall", "laea", "lcc"]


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


class WaterMaskResponse(ApiModel):
    """``/api/terrain/water-mask``: the water mask and the ESA classes on the DEM's grid (uint8, base64)."""

    water_mask_values_b64: str
    water_mask_dtype: str
    water_mask_dimensions: list[int]
    water_pixels: int
    total_pixels: int
    water_percentage: Number
    esa_values_b64: str
    esa_dtype: str
    esa_dimensions: list[int]
    resolution_m: Number | None = None
    from_cache: bool | None = None


class EsaLandCoverResponse(ApiModel):
    """``/api/terrain/esa-land-cover``: ESA WorldCover classes on the DEM's grid (uint8, base64)."""

    esa_values_b64: str
    esa_dtype: str
    esa_dimensions: list[int]
    resolution_m: Number | None = None
    refined: Any = Field(None, description="What each refinement step did (present when refine is on).")
    from_cache: bool | None = None


class SatelliteResponse(ApiModel):
    """``/api/terrain/satellite``: a JPEG (base64) with its box and size."""

    image: str
    bbox: list[Number] = Field(description="[west, south, east, north].")
    dimensions: list[int] = Field(description="[rows, columns] of the image.")


class DemSourceInfo(ApiModel):
    id: str
    label: str
    provider: str
    resolution_m: Number | None = None
    native_resolution_m: Number | None = None
    requires_api_key: bool
    available: bool
    note: str | None = None
    coverage: list[list[Number]] | None = None


class TerrainSources(ApiModel):
    """``GET /api/terrain/sources``: every registered DEM source and the server's default."""

    sources: list[DemSourceInfo]
    default_source: str | None = None
    opentopo_api_key_configured: bool
    h5_srtm_available: bool
    local_tile_store: dict[str, Any]


class BordersResponse(ApiModel):
    """``/api/terrain/borders``: grid codes 0 none, 1 state line, 2 country border."""

    grid_values_b64: str
    grid_dimensions: list[int]
    codes: dict[str, int]
    counts: dict[str, Any]


class RiverLinesResponse(ApiModel):
    """``/api/terrain/river-lines``: simplified HydroRIVERS polylines (``river_lines_payload``)."""

    count: int
    order_floor: int
    truncated: bool
    tolerance_deg: Number
    view: Any = None


class TrailsResponse(ApiModel):
    """``/api/terrain/trails``: ski and hiking relief grids (base64); ``skipped``/``error`` explain an empty answer."""

    ski_grid_values_b64: str | None = None
    hiking_grid_values_b64: str | None = None
    ski_area_grid_values_b64: str | None = None
    hiking_area_grid_values_b64: str | None = None
    ski_difficulty_grid_values_b64: str | None = None
    difficulty_classes: list[Any] = Field(default_factory=list)
    grid_dimensions: list[int]
    ski_count: int = 0
    hiking_count: int = 0
    feature_count: int = 0
    sources: list[Any] = Field(default_factory=list)
    source: str | None = None
    relief_m: Number | None = None
    skipped: str | None = None
    error: str | None = None
