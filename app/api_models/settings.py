"""Response models of ``/api/settings/*``: the lists, the combined payload and the region defaults.

``RegionDefaults`` repeats the values of ``app/defaults.py::REGION_DEFAULTS`` as field defaults so
they appear in the OpenAPI schema (this package may not import ``app.defaults``).
``tests/test_server/test_settings_models.py`` fails when the two diverge.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from app.api_models.base import ApiModel, Number


class ProjectionInfo(ApiModel):
    id: str
    name: str
    description: str


class ColormapInfo(ApiModel):
    id: str
    description: str | None = None


class DatasetInfo(ApiModel):
    id: str
    name: str
    description: str
    source: str | None = None
    requires_auth: bool = False


class ProjectionList(ApiModel):
    """``GET /api/settings/projections``."""

    projections: list[ProjectionInfo]


class ColormapList(ApiModel):
    """``GET /api/settings/colormaps``."""

    colormaps: list[ColormapInfo]


class DatasetList(ApiModel):
    """``GET /api/settings/datasets``."""

    datasets: list[DatasetInfo]


class AllSettings(ApiModel):
    """``GET /api/settings``: the three lists in one payload (SDK start-up)."""

    projections: list[ProjectionInfo]
    colormaps: list[ColormapInfo]
    datasets: list[DatasetInfo]


class CutSettings(ApiModel):
    active: str | None = None
    items: list[Any] = Field(default_factory=list)


class DemSettings(ApiModel):
    dim: int = 600
    depth_scale: Number = 0.5
    water_scale: Number = 0.05
    subtract_water: bool = True
    dem_source: str | None = Field(default=None, description="Resolved per request from the box and the API key.")
    show_sat: bool = False


class ProjectionSettings(ApiModel):
    projection: str = "cosine"
    maintain_dimensions: bool = False
    clip_valid_region: bool = True


class ViewSettings(ApiModel):
    colormap: str = "terrain"
    rescale_min: Number | None = None
    rescale_max: Number | None = None
    gridlines_show: bool = True
    gridlines_count: int = 10
    pixel_grid_show: bool = True
    real_grid_show: bool = True
    elevation_curve: Any = None
    elevation_curve_points: list[Any] = Field(default_factory=list)
    elevation_curve_vmin: Number | None = None
    elevation_curve_vmax: Number | None = None


class WaterSettings(ApiModel):
    dim: int = 600
    dataset: str = "esa"


class EsaSettings(ApiModel):
    dim: int = 600
    refine: bool = True


class SatelliteSettings(ApiModel):
    dim: int = 600


class ExportSettings(ApiModel):
    model_height: Number = 30.0
    base_height: Number = 10.0
    exaggeration: Number = 1.0
    mm_per_pixel: Number = 1.0
    z_mode: str = "auto"
    median_size: int = 3
    sea_level_cap: bool = False
    floor_val: Number = 0.0
    engrave_label: bool = False
    label_text: str = ""
    contours: bool = False
    contour_interval: Number = 100.0
    contour_style: str = "engraved"
    puzzle_z: Number | None = None


class SplitSettings(ApiModel):
    split_rows: int = 4
    split_cols: int = 4
    knob_width_mm: Number = 20.0
    knob_depth_mm: Number = 8.0
    clearance_mm: Number = 0.45
    corner_radius_mm: Number = 0.5
    knob_shape: str = "notched"
    chamfer_mm: Number = 0.4


class CitySettings(ApiModel):
    layers: list[str] = Field(default_factory=lambda: ["buildings", "roads", "waterways"])
    simplify_tolerance: Number = 0.5
    min_area: Number = 5.0
    roof_shapes: str = "auto"
    reference_landmarks: bool = False
    building_scale: Number = 1.0
    road_depression_m: Number = 0.0
    water_depression_m: Number = -2.0
    simplify_terrain: bool = True
    panorama_heights: str = "auto"


class HydrologySettings(ApiModel):
    source: str = "hydrorivers"
    min_order: int = 3
    width_scale: Number = 1.0
    scale_m: Number = 10
    depression_m: Number = -5.0
    order_exponent: Number = 1.5


class RegionDefaults(ApiModel):
    """The grouped settings a region starts with (the order of the fields is the order on the wire)."""

    cuts: CutSettings = Field(default_factory=CutSettings)
    dem: DemSettings = Field(default_factory=DemSettings)
    projection: ProjectionSettings = Field(default_factory=ProjectionSettings)
    view: ViewSettings = Field(default_factory=ViewSettings)
    water: WaterSettings = Field(default_factory=WaterSettings)
    esa: EsaSettings = Field(default_factory=EsaSettings)
    satellite: SatelliteSettings = Field(default_factory=SatelliteSettings)
    export: ExportSettings = Field(default_factory=ExportSettings)
    split: SplitSettings = Field(default_factory=SplitSettings)
    city: CitySettings = Field(default_factory=CitySettings)
    hydrology: HydrologySettings = Field(default_factory=HydrologySettings)


class DefaultSettings(ApiModel):
    """``GET /api/settings/default``."""

    settings: RegionDefaults
