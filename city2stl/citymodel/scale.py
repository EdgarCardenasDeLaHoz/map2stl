"""Constants, modes and the model scale of the vector city model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from geo2stl.geo import GeoGrid, bbox_diagonal_km

AUTO_TRUE_SCALE_MAX_KM = 20.0
TERRAIN_MAX_ERROR_MM = 0.05   # floor for the terrain mesh's vertical deviation from the DEM
SOURCE_VERTICAL_STEP_M = 1.0  # SRTM / Copernicus heights are stored in whole metres
SIMPLIFY_TOL_MM = 0.05        # outline simplification tolerance at model scale
SNAP_MM = 0.01                # coordinate grid for outlines
MIN_FOOTPRINT_MM2 = 0.3       # smaller footprints cannot print as a distinct feature
#: A leftover of an outline trimmed by its parts (mean width 2 * area / perimeter) narrower
#: than this is a sliver between walls, not a printable ledge: dropped by ``assemble_parts``.
MIN_LEFTOVER_WIDTH_MM = 0.4
#: An enclosure (``heights.is_low_default_footprint``) whose buildings / parts inside cover
#: less than this share of it is an open plaza ringed by a wall, not a solid block.
OPEN_ENCLOSURE_MAX_INNER_SHARE = 0.5
#: ... and it needs at least this many buildings / parts inside.
OPEN_ENCLOSURE_MIN_INNER = 2
#: A footprint this close to an enclosure's own outline (symmetric difference, share of
#: the outline's area) is a copy of it, not a building inside it.
ENCLOSURE_TWIN_DIFF = 0.05
PRINT_MIN_WIDTH_MM = 0.8      # two 0.4 mm extrusion lines: the narrowest reliable feature
# Segments per quarter circle of a round line buffer (LayerStyle.round_lines). 2 keeps a
# 0.5 mm river end within 0.04 mm of a true circle (under SIMPLIFY_TOL_MM) at a quarter
# of shapely's default vertex count; 100k reaches are 100k ends and confluences.
ROUND_QUAD_SEGS = 2
# Polygon count above which union_polygons unites in threaded tiles; below it one
# union_all is as fast. (2026-10-17, 100k synthetic reaches: 31 s plain, 21 s tiled.)
TILED_UNION_MIN = 5000
TILED_UNION_TILE_MM = 25.0
MAX_SLENDERNESS = 8.0         # extruded height <= this x footprint width (snaps off otherwise)

PAD_LAYERS = ("buildings", "churches", "towers")   # extruded, not RING_LAYERS
PAD_MAX_DROP_MM = 3.0     # a building on a bigger drop keeps the buried skirt (no pit)

Mode = Literal["extrude", "raised", "engraved", "water", "canopy"]
Mesh = tuple[np.ndarray, np.ndarray]



@dataclass(frozen=True)
class ModelScale:
    """Maps DEM pixels and metres to model millimetres."""

    mm_per_px: float
    m_per_px: float          # ground metres per DEM pixel (mean of x and y)
    z_mode: Literal["true", "fit"]
    z_mm_per_m: float        # vertical mm per metre of elevation (and of building height)
    exaggeration: float
    elev_min_m: float
    base_mm: float

    def z_mm(self, elev_m):
        return self.base_mm + (np.asarray(elev_m) - self.elev_min_m) * self.z_mm_per_m

    def describe(self) -> dict:
        return {
            "mm_per_px": self.mm_per_px, "m_per_px": round(self.m_per_px, 3),
            "scale_1_to": round(self.m_per_px * 1000 / self.mm_per_px),
            "z_mode": self.z_mode, "z_mm_per_m": round(self.z_mm_per_m, 5),
            "vertical_exaggeration": round(
                self.z_mm_per_m / (self.mm_per_px / self.m_per_px), 3),
            "base_mm": self.base_mm,
        }


def choose_scale(
    bbox: dict,
    dem_shape: tuple[int, int],
    elev_min_m: float,
    elev_max_m: float,
    *,
    mm_per_px: float = 1.0,
    z_mode: Literal["auto", "true", "fit"] = "auto",
    exaggeration: float = 1.0,
    fit_height_mm: float = 30.0,
    base_mm: float = 5.0,
) -> ModelScale:
    """Pick the vertical scale: true x exaggeration below the auto threshold, else fit."""
    m_per_px = GeoGrid(bbox, dem_shape).m_per_px
    if z_mode == "auto":
        z_mode = "true" if bbox_diagonal_km(bbox) < AUTO_TRUE_SCALE_MAX_KM else "fit"
    if z_mode == "true":
        z_mm_per_m = mm_per_px / m_per_px * exaggeration
    else:
        relief = max(elev_max_m - elev_min_m, 1e-6)
        z_mm_per_m = fit_height_mm / relief * exaggeration
    return ModelScale(mm_per_px, m_per_px, z_mode, z_mm_per_m, exaggeration,
                      float(elev_min_m), base_mm)
