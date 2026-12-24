"""Vector city model: terrain + OSM layers merged into one printable solid.

The DEM is the terrain; every other layer stays vector (polygons -> prisms or
terrain-following slabs) and is merged in 3D with manifold3d, so no pixel
checkerboard is introduced into building or road outlines. One scale serves all
layers:

* horizontal: ``mm_per_px`` (default 1 DEM pixel = 1 mm);
* vertical: ``ModelScale`` — true scale x exaggeration for regions whose diagonal
  is under ``AUTO_TRUE_SCALE_MAX_KM``, fit-to-height above (a large region at
  true scale prints nearly flat). Always overridable.

Simplification is bounded by what the print and the data can resolve, not by a
face budget: the terrain is an adaptive triangulation within max(0.05 mm, half the
source DEM's 1 m vertical step at model scale) of the (median-filtered) DEM at
every pixel — detail finer than that is quantisation noise from upsampling, not
terrain; vector outlines are simplified to
``SIMPLIFY_TOL_MM`` and snapped to a ``SNAP_MM`` grid (so walls two buildings
share stay exactly coincident and merge cleanly). Both tolerances are far below a
0.4 mm nozzle / 0.1 mm layer.

Extruded layers (buildings, walls, towers, ...) sit on the highest terrain point
under their footprint and carry a skirt down to the lowest, so nothing floats on
a slope and nothing is buried. Walls and fortifications (``RING_LAYERS``) print a
polygon as its outline ring and are cut into ``WALL_PIECE_MM`` pieces first
(``split_on_ground``), so their top follows the ground instead of standing at the
highest point of a hillside. Surface layers (roads, green, rail, trails) are
slabs that follow the terrain, raised or engraved. Water is cut flat.

Outputs: ``merged`` (one watertight solid) and ``parts`` (terrain plus one
non-overlapping solid per layer, for multi-material 3MF).
See docs/plans/active/F-CITYMODEL-vector-city-model.md.
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import manifold3d as mf
import numpy as np
import shapely
import shapely.geometry
import trimesh
from numpy2stl.core.extrude import close_surface, orient_ccw, prism, prisms
from numpy2stl.core.heightfield import tin_solid
from numpy2stl.processing.boolean import from_manifold, to_manifold, union
from numpy2stl.processing.decimate import heightfield_tin
from rasterio.features import rasterize
from rasterio.transform import Affine
from scipy.ndimage import map_coordinates, median_filter
from shapely.geometry import Polygon, box

from city2stl.heights import min_height_from_tags
from city2stl.landmarks import LandmarkPlan
from city2stl.roofed_cache import roofed_many
from city2stl.roofs import building_solids
from geo2stl.geo import GeoGrid, bbox_diagonal_km

logger = logging.getLogger(__name__)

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

Mode = Literal["extrude", "raised", "engraved", "water", "canopy"]
Mesh = tuple[np.ndarray, np.ndarray]


# ---------------------------------------------------------------------------
# Scale
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Layers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LayerStyle:
    """How one OSM layer becomes geometry."""

    mode: Mode
    enabled: bool = True
    height_scale: float = 1.0     # extrude: multiplier on height_m x z_mm_per_m
    offset_mm: float = 0.4        # raised: height above terrain; engraved/water: depth
    line_width_m: float = 4.0     # buffer width for line features without their own width
    min_height_mm: float = 0.4    # extrude: never thinner than this
    min_width_mm: float = PRINT_MIN_WIDTH_MM   # narrower features are widened to this
    max_slenderness: float = MAX_SLENDERNESS   # extrude: height cap as a multiple of width (0 = off)
    # extrude: print-scale reduction of flat roofs (merge_flat_roofs). Touching buildings
    # whose tops round to the same print layer become one solid. The outline stays as
    # drawn by default (user, 2026-10-02: "Keep gaps as drawn"); min_gap_mm > 0 also
    # closes narrower gaps and outline_tol_mm > 0 simplifies the merged outline.
    merge_flat: bool = True
    layer_height_mm: float = 0.1  # print layer: tops closer than this print as one
    min_gap_mm: float = 0.0       # 0: only touching footprints merge, no gap is closed
    outline_tol_mm: float = 0.0   # 0: merged outlines are not simplified further
    # Lines buffered with round caps and joins instead of flat / mitre: a river
    # network's reaches then meet without notches or spikes at the confluences.
    round_lines: bool = False
    # engraved: > 0 cuts each feature to its own ``depth_mm`` property, rounded to a
    # multiple of this step (never less than one step); features of one depth class
    # are united before they are cut. 0: every feature is cut offset_mm deep.
    depth_step_mm: float = 0.0


DEFAULT_LAYERS: dict[str, LayerStyle] = {
    "buildings":      LayerStyle("extrude"),
    "fortifications": LayerStyle("extrude", line_width_m=4.0),
    "walls":          LayerStyle("extrude", line_width_m=3.0),
    "towers":         LayerStyle("extrude", line_width_m=3.0),
    "churches":       LayerStyle("extrude"),
    "roads":          LayerStyle("raised", offset_mm=0.4, line_width_m=7.0),
    "railways":       LayerStyle("raised", offset_mm=0.3, line_width_m=4.0),
    # Optional (off unless a request enables it): hiking paths and tracks outside
    # town (geo2stl.trails, filter_trails); the Mountain preset turns it on.
    "trails":         LayerStyle("raised", enabled=False, offset_mm=0.3, line_width_m=3.0),
    "green":          LayerStyle("raised", offset_mm=0.2),
    # OSM landuse residential / commercial / retail / industrial as a flat plateau under
    # the buildings (they extrude on top). Off unless a request enables it; the city
    # model task turns it on by itself on models finer than 1:5000 (builtup_for_scale).
    "builtup":        LayerStyle("raised", enabled=False, offset_mm=0.5),
    "waterways":      LayerStyle("water", offset_mm=1.0, line_width_m=6.0),
    # Vector rivers (HydroRIVERS / Natural Earth reaches from the mesh export's
    # river_features, not from OSM): each reach cut to its own print depth
    # (``depth_mm``) along the terrain, in 0.05 mm classes; 0.5 mm wide at least,
    # as the raster carve (app.server.core.export.RIVER_MIN_WIDTH_MM).
    "rivers":         LayerStyle("engraved", offset_mm=0.5, line_width_m=20.0,
                                 min_width_mm=0.5, round_lines=True, depth_step_mm=0.05),
    # Lidar tree canopy (city2stl.canopy): built only when the caller passes a canopy layer
    # to build_on_terrain (no OSM features; off where no survey covers the box).
    "trees":          LayerStyle("canopy"),
}
# Earlier layers win where layers overlap in the multi-part output.
LAYER_PRIORITY = ["buildings", "fortifications", "walls", "towers", "churches",
                  "waterways", "rivers", "roads", "railways", "trails", "green", "builtup", "trees"]

# Layers whose *polygons* print as their outline ring (exterior and interior rings
# buffered by the layer's line width), not as a filled area: a castle precinct or a
# walled enclosure mapped as an area is a wall around open ground. Filled, Granada's
# Alhambra (a 10 ha fortification polygon) became one slab over 93 of its 94
# buildings (user, 2026-10-14: "Outline ring only"). Towers stay filled: solid.
# These layers' footprints (rings and buffered lines alike) are also extruded in
# WALL_PIECE_MM pieces (split_on_ground), each on the ground under it.
RING_LAYERS = ("walls", "fortifications")
WALL_PIECE_MM = 2.0   # grid cell a wall is cut into, so its top steps with the ground

# OSM waterway class -> typical channel width (m) when the feature has no width tag.
_WATERWAY_WIDTH_M = {"river": 20.0, "canal": 12.0, "stream": 4.0, "drain": 2.0, "ditch": 1.5}

# A downhill run mapped only as a centre line is buffered this wide (m), not by the 3 m of a
# footpath: a run is an open slope about this wide, 2 mm on the print at 1:15,000 (F-PISTES).
# Pistes mapped as areas keep their outline; nordic / skitour lines and paths stay 3 m.
PISTE_LINE_WIDTH_M = 30.0


def is_downhill_piste(props: dict) -> bool:
    """A downhill ski run: ``piste:type=downhill``, or, with no ``piste:type``, a
    ``route=piste|ski`` relation."""
    def tag(key: str) -> str:
        v = props.get(key)
        return v.strip().lower() if isinstance(v, str) else ""
    ptype = tag("piste:type")
    if ptype:
        return ptype == "downhill"
    return tag("route") in ("piste", "ski")


def trail_kind(props: dict) -> str:
    """``"ski"`` for a ski feature (any ``piste:*`` tag, ``route=piste|ski``,
    ``landuse=winter_sports``), else ``"hiking"``."""
    def tag(key: str) -> str:
        v = props.get(key)
        return v.strip().lower() if isinstance(v, str) else ""
    if any(str(k).startswith("piste:") and v not in (None, "") for k, v in props.items()):
        return "ski"
    if tag("route") in ("piste", "ski") or tag("landuse") == "winter_sports":
        return "ski"
    return "hiking"


def filter_trail_kinds(features: list[dict], kinds: dict | None) -> list[dict]:
    """The trail features the ``{ski, hiking, areas}`` switches keep (a missing or
    non-False key keeps all of that kind). ``areas`` False drops Polygon/MultiPolygon
    features; ski runs mapped as lines stay."""
    k = kinds if isinstance(kinds, dict) else {}
    ski, hiking, areas = (k.get(n) is not False for n in ("ski", "hiking", "areas"))
    if ski and hiking and areas:
        return list(features)
    out = []
    for f in features:
        if not (ski if trail_kind(f.get("properties") or {}) == "ski" else hiking):
            continue
        if not areas and (f.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon"):
            continue
        out.append(f)
    return out


def resolve_layers(overrides: dict | None) -> dict[str, LayerStyle]:
    """DEFAULT_LAYERS updated with {layer: {field: value}} overrides from a request."""
    layers = dict(DEFAULT_LAYERS)
    for name, fields in (overrides or {}).items():
        base = layers.get(name, LayerStyle("raised"))
        allowed = {k: v for k, v in fields.items() if k in LayerStyle.__dataclass_fields__}
        layers[name] = replace(base, **allowed)
    return layers


# ---------------------------------------------------------------------------
# Terrain and georeferencing
# ---------------------------------------------------------------------------

@dataclass
class Terrain:
    """The terrain heightfield in model millimetres, plus the lon/lat -> mm mapping.

    DEM pixel (row i, col j) is the point x = j*s, y = (H-1-i)*s (north up).
    """

    z: np.ndarray            # (H, W) top surface in mm, row 0 = north
    bbox: dict
    scale: ModelScale
    rect: Polygon = field(init=False)
    tin_xy: np.ndarray | None = None   # adaptive terrain vertices (mm), set by terrain_solid
    # Level pads (F-PLINTH): the heightfield before :func:`level_pads`, and its one-layer
    # minimum drop. Set, :meth:`seats` puts a padded building on its own lowest ground.
    unpadded: np.ndarray | None = None
    pad_min_mm: float = 0.0

    def __post_init__(self) -> None:
        h, w = self.z.shape
        s = self.scale.mm_per_px
        self.rect = box(0.0, 0.0, (w - 1) * s, (h - 1) * s)

    def _lonlat_affine(self) -> tuple[np.ndarray, np.ndarray]:
        """(scale, offset): model mm = lon/lat * scale + offset."""
        h, w = self.z.shape
        s = self.scale.mm_per_px
        n, so, e, wst = (self.bbox[k] for k in ("north", "south", "east", "west"))
        fx, fy = w / (e - wst) * s, h / (n - so) * s
        return np.array([fx, fy]), np.array([-wst * fx - 0.5 * s, (h - 0.5) * s - n * fy])

    def project(self, geoms: np.ndarray) -> np.ndarray:
        """lon/lat geometries -> model mm (vectorised)."""
        k, off = self._lonlat_affine()
        return shapely.transform(geoms, lambda c: c * k + off)

    def unproject_xy(self, xy_mm: np.ndarray) -> np.ndarray:
        """Model mm points (N, 2) -> lon/lat (N, 2); the inverse of :meth:`project`."""
        k, off = self._lonlat_affine()
        return (np.asarray(xy_mm, dtype=np.float64) - off) / k

    @property
    def mm_per_m(self) -> float:
        """Horizontal model mm per ground metre."""
        return self.scale.mm_per_px / self.scale.m_per_px

    def m_to_mm(self, metres):
        return np.asarray(metres) / self.scale.m_per_px * self.scale.mm_per_px

    def sample(self, x_mm, y_mm) -> np.ndarray:
        """Bilinear terrain height (mm) at model coordinates."""
        h, _ = self.z.shape
        s = self.scale.mm_per_px
        return map_coordinates(self.z, [(h - 1) - np.asarray(y_mm) / s, np.asarray(x_mm) / s],
                               order=1, mode="nearest")

    def seats(self, polys: Sequence[Polygon], hi: np.ndarray) -> np.ndarray:
        """The ground each footprint's top is measured from: ``hi`` (the highest ground
        under it), except for a building :func:`level_pads` gave a pad, which stands on
        the lowest ground under it on the unpadded terrain. The pad keeps the terrain at
        or below that level under the whole footprint, so the wall shows its full height
        on the downhill side and the top is that level + height."""
        if self.unpadded is None or not len(polys):
            return hi
        lo0, hi0 = Terrain(self.unpadded, self.bbox, self.scale).ranges_under(polys)
        drop = hi0 - lo0
        padded = np.isfinite(drop) & (drop >= self.pad_min_mm) & (drop <= PAD_MAX_DROP_MM)
        return np.where(padded, np.maximum(lo0, hi), hi)

    def ranges_under(self, polys: Sequence[Polygon]) -> tuple[np.ndarray, np.ndarray]:
        """Per footprint (min, max) terrain height: its vertices plus the DEM cells inside."""
        n = len(polys)
        lo, hi = np.full(n, np.inf), np.full(n, -np.inf)
        if not n:
            return lo, hi
        arr = np.asarray(polys, dtype=object)
        coords, idx = shapely.get_coordinates(arr, return_index=True)
        zv = self.sample(coords[:, 0], coords[:, 1])
        np.minimum.at(lo, idx, zv)
        np.maximum.at(hi, idx, zv)
        k, cells = self.cells_inside(arr)
        zc = self.z.ravel()[cells]
        np.minimum.at(lo, k, zc)
        np.maximum.at(hi, k, zc)
        return lo, hi

    def cells_inside(self, polys: np.ndarray, max_cells: int = 20_000_000
                     ) -> tuple[np.ndarray, np.ndarray]:
        """(polygon index, flat DEM index) of every DEM cell whose centre lies inside
        each polygon (what ``rasterize`` burns, but overlapping polygons each keep
        their cells). One vectorised point-in-polygon test over the candidate cells
        of every bounding box: rasterio's rasterize converted each of 25k footprints
        through ``__geo_interface__`` (8 s for Granada). Bounding boxes adding up to
        more than ``max_cells`` cells fall back to rasterize (largest wins overlaps).
        """
        h, w = self.z.shape
        s = self.scale.mm_per_px
        b = shapely.bounds(polys)
        ok = np.isfinite(b).all(axis=1)
        j0 = np.clip(np.ceil(b[:, 0] / s), 0, w)
        j1 = np.clip(np.floor(b[:, 2] / s), -1, w - 1)
        i0 = np.clip(np.ceil((h - 1) - b[:, 3] / s), 0, h)      # rows grow southwards
        i1 = np.clip(np.floor((h - 1) - b[:, 1] / s), -1, h - 1)
        nj = np.where(ok, np.maximum(j1 - j0 + 1, 0), 0).astype(np.int64)
        ni = np.where(ok, np.maximum(i1 - i0 + 1, 0), 0).astype(np.int64)
        cnt = nj * ni
        total = int(cnt.sum())
        if total > max_cells:
            labels = rasterize(((p, k + 1) for k, p in enumerate(polys)), out_shape=(h, w),
                               transform=Affine(s, 0, -0.5 * s, 0, -s, (h - 0.5) * s),
                               fill=0, dtype="int32").ravel()
            cells = np.flatnonzero(labels)
            return labels[cells] - 1, cells
        if not total:
            return np.zeros(0, np.int64), np.zeros(0, np.int64)
        k = np.repeat(np.arange(len(polys)), cnt)
        r = np.arange(total) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        row = i0[k].astype(np.int64) + r // nj[k]
        col = j0[k].astype(np.int64) + r % nj[k]
        # Prepared, a polygon answers each point from its own index instead of walking
        # every edge: Cartagena's coastline / wetland polygons took 10 s, now < 0.1 s.
        shapely.prepare(polys)
        inside = shapely.contains_xy(polys[k], col * s, ((h - 1) - row) * s)
        return k[inside], (row * w + col)[inside]


def prepare_dem(dem_m: np.ndarray, median_size: int = 3) -> np.ndarray:
    """Fill NaNs with the lowest real elevation and median-filter away upsampling blocks."""
    dem = np.asarray(dem_m, dtype=np.float64).copy()
    bad = ~np.isfinite(dem)
    if bad.all():
        raise ValueError("DEM contains no finite elevation values")
    if bad.any():
        dem[bad] = np.nanmin(np.where(bad, np.nan, dem))
    if median_size and median_size > 1:
        dem = median_filter(dem, size=median_size, mode="nearest")
    return dem


def terrain_tin(z: np.ndarray, max_error: float = TERRAIN_MAX_ERROR_MM,
                seed_step: int = 8, max_iter: int = 80) -> tuple[np.ndarray, np.ndarray]:
    """Adaptive terrain triangulation within ``max_error`` mm at every pixel.

    See ``numpy2stl.processing.decimate.heightfield_tin``. Returns (pixel indices
    into z.ravel(), triangles over those indices).
    """
    return heightfield_tin(z, max_error, seed_step=seed_step, max_iter=max_iter)


def terrain_solid(terrain: Terrain, max_error: float = TERRAIN_MAX_ERROR_MM,
                  cache: bool = False) -> Mesh:
    """Watertight terrain block: adaptive top surface, side walls, flat bottom at z = 0.

    ``cache``: read / write the solid in the ``city_terrain`` disk cache, keyed by
    the heightfield's bytes, ``max_error`` and ``mm_per_px`` (city2stl.model_cache).
    """
    from city2stl import model_cache

    key = model_cache.terrain_key(terrain.z, max_error, terrain.scale.mm_per_px)
    hit = model_cache.read_mesh(model_cache.NS_TERRAIN, key) if cache else None
    if hit is not None:
        v, f, _ = hit
    else:
        v, f = tin_solid(terrain.z, max_error, mm_per_px=terrain.scale.mm_per_px)
        if cache:
            model_cache.write_mesh(model_cache.NS_TERRAIN, key, v, f)
    terrain.tin_xy = v[: len(v) // 2, :2]
    return v, f


# ---------------------------------------------------------------------------
# Feature geometry
# ---------------------------------------------------------------------------

def _line_width_m(layer: str, props: dict, style: LayerStyle) -> float:
    for key in ("road_width_m", "width"):
        try:
            val = float(str(props.get(key)).split()[0])
            if val > 0:
                return val
        except (TypeError, ValueError, IndexError):
            pass
    if layer == "waterways":
        return _WATERWAY_WIDTH_M.get(str(props.get("waterway") or ""), style.line_width_m)
    if layer == "trails" and is_downhill_piste(props):
        return PISTE_LINE_WIDTH_M
    return style.line_width_m


def _widths(polys: np.ndarray) -> np.ndarray:
    """Footprint width: short side of the minimum rotated rectangle."""
    rect = shapely.minimum_rotated_rectangle(polys)
    c = shapely.get_coordinates(rect).reshape(len(polys), -1, 2)[:, :3]
    return np.minimum(np.linalg.norm(c[:, 1] - c[:, 0], axis=1),
                      np.linalg.norm(c[:, 2] - c[:, 1], axis=1))


def widen_thin(geoms: np.ndarray, min_width_mm: float) -> tuple[np.ndarray, int]:
    """Polygons narrower than *min_width_mm* grown to it (mitre buffer); (geoms, count)."""
    geoms = np.asarray(geoms, dtype=object)
    if not len(geoms):
        return geoms, 0
    w = _widths(geoms)
    thin = w < min_width_mm
    if thin.any():
        geoms = geoms.copy()
        geoms[thin] = shapely.buffer(geoms[thin], (min_width_mm - w[thin]) / 2, join_style="mitre")
    return geoms, int(thin.sum())


def _pinched(poly: Polygon) -> bool:
    """True if an interior ring touches the exterior or another interior ring."""
    rings = [shapely.LinearRing(r) for r in poly.interiors]
    shell = shapely.LinearRing(poly.exterior)
    return any(r.intersects(shell) for r in rings) or any(
        a.intersects(b) for i, a in enumerate(rings) for b in rings[i + 1:])


def _depinch(parts: np.ndarray, owner: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Open pinched holes of snapped polygons by one snap step (shrink, then grow).

    A hole touching its outline at one point is a valid polygon, but its prism
    shares that vertex between two walls (not manifold). Only pinched polygons are
    touched, and the buffer runs on the geometry without its precision grid and is
    re-snapped: on the grid itself a one-step negative buffer empties some valid
    holed polygons (Palacio de Carlos V, 403 mm2 -> 0). A result under 99% of the
    original area (or empty) is discarded and the original kept.
    """
    holed = np.flatnonzero(shapely.get_num_interior_rings(parts) > 0)
    changed = False
    for i in holed:
        if not _pinched(parts[i]):
            continue
        raw = shapely.set_precision(parts[i], 0)
        fixed = shapely.buffer(shapely.buffer(raw, -SNAP_MM, join_style="mitre"),
                               SNAP_MM, join_style="mitre")
        fixed = shapely.set_precision(fixed, SNAP_MM)
        if not shapely.is_empty(fixed) and shapely.area(fixed) >= 0.99 * shapely.area(parts[i]):
            parts[i] = fixed
            changed = True
    if changed:
        parts, sub = shapely.get_parts(parts, return_index=True)
        owner = owner[sub]
    return parts, owner


def feature_polygons(name: str, features: list[dict], style: LayerStyle,
                     terrain: Terrain) -> tuple[list[Polygon], list[dict], dict]:
    """Features as clipped, simplified, snapped model-mm polygons (vectorised).

    Lines are buffered by their width (:func:`_line_width_m`), flat caps and mitre
    joins unless ``style.round_lines`` (round, :data:`ROUND_QUAD_SEGS`). Polygons in
    ``RING_LAYERS`` (walls, fortifications) become their outline ring: every
    exterior and interior ring buffered by the same width, centred on the
    outline, so they print like a line wall drawn around the area (a polygon
    narrower than the width comes out filled). From there both follow the line
    path; :func:`build_layer` extrudes them in ground-following pieces
    (:func:`split_on_ground`).

    Features narrower than ``style.min_width_mm`` at model scale are widened to it
    (a 2 m trail at 1:3500 is 0.6 mm: below what a 0.4 mm nozzle lays down).
    Extruded footprints (buildings) are not, and none is dropped for its size: they
    print as drawn (user, 2026-10-02: widening grew 0.2 mm rowhouses 0.3 mm into the
    street, and lone sheds into blobs; the slicer prints what it can of a thin one).
    Polygons whose hole touches the outline (pinched) have it opened by one snap step
    (:func:`_depinch`); holed polygons that are not pinched are left alone.
    Returns (polygons, their properties, counts: ``dropped`` = features that
    produced nothing, ``widened``).
    """
    feats = [f for f in features if f.get("geometry")
             and not (name == "waterways" and (f.get("properties") or {}).get("natural") == "coastline")]
    counts = {"dropped": len(features) - len(feats), "widened": 0}
    if not feats:
        return [], [], counts
    props = [f.get("properties") or {} for f in feats]
    geoms = shapely.from_geojson([json.dumps(f["geometry"]) for f in feats], on_invalid="ignore")
    geoms = terrain.project(geoms)
    type_id = shapely.get_type_id(geoms)
    lines = (type_id == 1) | (type_id == 5)
    rings = ((type_id == 3) | (type_id == 6)) if name in RING_LAYERS else np.zeros_like(lines)
    if lines.any() or rings.any():
        banded = lines | rings
        width = terrain.m_to_mm([_line_width_m(name, props[i], style)
                                 for i in np.flatnonzero(banded)])
        counts["widened"] += int((width < style.min_width_mm).sum())
        half = np.maximum(width, style.min_width_mm) / 2
        is_line = lines[banded]
        if style.round_lines:
            geoms[lines] = shapely.buffer(geoms[lines], half[is_line], quad_segs=ROUND_QUAD_SEGS,
                                          cap_style="round", join_style="round")
        else:
            geoms[lines] = shapely.buffer(geoms[lines], half[is_line], cap_style="flat",
                                          join_style="mitre")
        if rings.any():
            # Outline band: the polygon grown by half the width minus it shrunk by
            # as much (mitre joins, as the lines; holes get their own band).
            area = shapely.make_valid(geoms[rings])
            h = half[~is_line]
            geoms[rings] = shapely.difference(shapely.buffer(area, h, join_style="mitre"),
                                              shapely.buffer(area, -h, join_style="mitre"))
    geoms = shapely.make_valid(geoms)
    areas = (~lines) & (shapely.get_type_id(geoms) >= 3) & ~shapely.is_empty(geoms)
    if areas.any() and style.mode != "extrude":
        idx = np.flatnonzero(areas)
        geoms[idx], n = widen_thin(geoms[idx], style.min_width_mm)
        counts["widened"] += n
    geoms = shapely.simplify(geoms, SIMPLIFY_TOL_MM, preserve_topology=True)
    geoms = shapely.intersection(geoms, terrain.rect)
    geoms = shapely.set_precision(geoms, SNAP_MM)
    parts, owner = shapely.get_parts(geoms, return_index=True)
    parts, owner = _depinch(parts, owner)
    # Extruded footprints print as drawn: only an empty one is dropped.
    min_area = 0.0 if style.mode == "extrude" else MIN_FOOTPRINT_MM2
    area = shapely.area(parts)
    polys_mask = (shapely.get_type_id(parts) == 3) & (area > 0) & (area >= min_area)
    out_polys = list(parts[polys_mask])
    out_props = [props[k] for k in owner[polys_mask]]
    produced = np.zeros(len(feats), bool)
    produced[owner[polys_mask]] = True
    counts["dropped"] += int((~produced).sum())
    return out_polys, out_props, counts


def _part_height_m(height_m: float, base_m: float) -> float:
    """Top (m above the ground) of a part whose own height is *height_m* above *base_m*.

    A ``height_m`` at or under the base was worked out from the ground (a default or a
    levels guess, e.g. 10 m for a part with ``min_height=20``): read it as the part's
    own extent, so the part gets a body instead of vanishing.
    """
    return height_m if height_m > base_m else base_m + height_m


def _roof(props: dict, height_m: float, z_per_m: float, base_m: float = 0.0
          ) -> tuple[str, float]:
    """(roof shape, roof height in mm) as built: a roof lower than 0.2 mm is flat.

    The default roof height and its cap follow the part's own extent (top - base).
    """
    shape_ = str(props.get("roof:shape") or "flat").lower().strip()
    if shape_ == "flat":
        return shape_, 0.0
    try:
        roof_m = float(str(props.get("roof:height")).split()[0])
    except (TypeError, ValueError, IndexError):
        roof_m = 0.3 * (height_m - base_m)
    roof_mm = min(max(roof_m, 0.0), 0.5 * (height_m - base_m)) * z_per_m
    if roof_mm <= 0.2:            # below print resolution: flat at full height
        return "flat", 0.0
    return shape_, roof_mm


def _roofed(poly: Polygon, props: dict, z_floor: float, ground_hi: float,
            z_per_m: float, style: LayerStyle, cap_mm: float = math.inf,
            base_mm: float = 0.0) -> list[Mesh]:
    """Solids for one building from the skirt floor to its roof (``city2stl.roofs``).

    OSM ``height`` includes the roof: the eave sits roof-height below the top.
    ``cap_mm`` limits the height above the ground (slenderness rule); ``base_mm`` is
    the part's base above the ground (the roof never reaches below it).
    """
    base_m = base_mm / z_per_m if z_per_m > 0 else 0.0
    height_m = _part_height_m(float(props.get("height_m") or 10.0), base_m)
    total = max(min(height_m * z_per_m, cap_mm), style.min_height_mm)
    shape_, roof_mm = _roof(props, height_m, z_per_m, base_m)
    roof_mm = min(roof_mm, max(total - base_mm, 0.0))
    top = ground_hi + total
    if shape_ == "flat":   # a prism (GEOS triangulation) is closed by construction
        m = prism(poly, z_floor, top)
        return [m] if m is not None else []
    try:
        solids = building_solids(poly, z_floor, top - roof_mm, roof_mm, shape_, props)
    except (RuntimeError, ValueError) as exc:   # Triangle on a sliver the snap left behind
        logger.debug("roof %s failed (%s); flat at mid-roof", shape_, exc)
        solids = []
    good = [m for m in solids if _manifold(m).status() == mf.Error.NoError]
    if len(good) == len(solids) and good:
        return good
    # Keep the building if a roof cannot be closed: flat at mid-roof height.
    m = prism(poly, z_floor, top - roof_mm / 2)
    return [m] if m is not None else []


def split_on_ground(polys: list[Polygon], cell_mm: float = WALL_PIECE_MM
                    ) -> tuple[list[Polygon], np.ndarray]:
    """Footprints cut by a ``cell_mm`` grid (origin 0, 0): (pieces, owner index).

    For ``RING_LAYERS``: extruded whole, a wall's top is the highest ground under
    the whole wall plus its height, so a wall running down a slope stands that
    slope's relief too tall at its foot (the Alhambra's outline ring: 52 m where
    it should be 12). Each piece is extruded on the ground under it instead, so the
    top steps with the terrain (at most ``cell_mm`` x the slope between pieces).
    Pieces of neighbouring footprints share the grid's cut lines.
    """
    if not polys:
        return [], np.zeros(0, np.int64)
    arr = np.asarray(polys, dtype=object)
    b = shapely.bounds(arr)
    i0 = np.floor(b[:, 0] / cell_mm).astype(np.int64)
    j0 = np.floor(b[:, 1] / cell_mm).astype(np.int64)
    ni = np.maximum(np.ceil(b[:, 2] / cell_mm).astype(np.int64) - i0, 1)
    nj = np.maximum(np.ceil(b[:, 3] / cell_mm).astype(np.int64) - j0, 1)
    cnt = ni * nj
    k = np.repeat(np.arange(len(arr)), cnt)
    r = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    ci, cj = i0[k] + r // nj[k], j0[k] + r % nj[k]
    cells = shapely.box(ci * cell_mm, cj * cell_mm, (ci + 1) * cell_mm, (cj + 1) * cell_mm)
    shapely.prepare(arr)
    hit = shapely.intersects(arr[k], cells)
    k, cells = k[hit], cells[hit]
    cut = shapely.make_valid(shapely.set_precision(shapely.intersection(arr[k], cells), SNAP_MM))
    parts, sub = shapely.get_parts(cut, return_index=True)
    ok = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 0)
    return list(parts[ok]), k[sub[ok]]


def merge_flat_roofs(polys: list[Polygon], props: list[dict], lo: np.ndarray, hi: np.ndarray,
                     base: np.ndarray, cap: np.ndarray, z_per_m: float, style: LayerStyle,
                     rect: Polygon) -> tuple[list[Mesh], np.ndarray, dict]:
    """Print-scale reduction: flat roofs that print at the same layer become one solid.

    Candidates are flat-roofed buildings standing on the ground (no
    ``building:part``, no ``min_height``; landmark overrides were already taken
    out). Their *absolute* top - highest ground under the footprint plus the
    height, after the min-height and slenderness rules - is rounded to
    ``style.layer_height_mm``: two tops in the same layer print as one surface.
    Candidates in the same layer that touch (or are closer than
    ``style.min_gap_mm``, 0 by default) form a group; each group is unioned,
    closed by half that gap (``buffer(+g/2).buffer(-g/2)``, mitre; skipped at 0),
    simplified at ``style.outline_tol_mm`` (skipped at 0), snapped and exploded,
    and every resulting polygon is one prism from the group's lowest skirt floor
    to its highest top (all within one layer).

    The slicer would draw the same outline, so this is lossless at print scale;
    what it saves is one solid (and its walls against its neighbours) per
    building. Hillside cities merge little (the ground under each building
    differs); flat ones merge whole blocks. Buildings in no group are left to
    the caller. Returns (solids, mask of the buildings merged, counts).
    """
    n = len(polys)
    counts = {"merged_from": 0, "merged_into": 0}
    merged = np.zeros(n, bool)
    if not style.merge_flat or n < 2:
        return [], merged, counts
    height_m = np.array([float(p.get("height_m") or 10.0) for p in props])
    flat = np.array([base[k] <= 0 and not is_part(props[k])
                     and _roof(props[k], height_m[k], z_per_m)[0] == "flat" for k in range(n)])
    idx = np.flatnonzero(flat)
    if len(idx) < 2:
        return [], merged, counts
    total = np.maximum(np.minimum(height_m[idx] * z_per_m, cap[idx]), style.min_height_mm)
    top = hi[idx] + total
    floor = np.maximum(lo[idx] - 0.2, 0.0)
    layer = np.round(top / max(style.layer_height_mm, 1e-6)).astype(np.int64)
    arr = np.asarray(polys, dtype=object)[idx]
    a, b = shapely.STRtree(arr).query(arr, predicate="dwithin", distance=style.min_gap_mm)
    same = (a < b) & (layer[a] == layer[b])
    if not same.any():
        return [], merged, counts
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = len(idx)
    _, comp = connected_components(coo_matrix((np.ones(same.sum()), (a[same], b[same])),
                                              shape=(m, m)), directed=False)
    size = np.bincount(comp)
    group_ids = np.flatnonzero(size > 1)
    r = style.min_gap_mm / 2
    unions = np.array([shapely.union_all(arr[comp == g]) for g in group_ids], dtype=object)
    closed = (shapely.buffer(shapely.buffer(unions, r, join_style="mitre"), -r, join_style="mitre")
              if r > 0 else unions)
    if style.outline_tol_mm > 0:
        closed = shapely.simplify(closed, style.outline_tol_mm, preserve_topology=True)
    # Mitre closing + simplify can leave a self-touching ring (Granada: GEOS "side
    # location conflict" in the intersection); make_valid may add stray lines, which
    # the polygon filter below drops.
    closed = shapely.make_valid(closed)
    closed = shapely.set_precision(shapely.intersection(closed, rect), SNAP_MM)
    parts, owner = shapely.get_parts(closed, return_index=True)
    parts, owner = _depinch(parts, owner)   # open pinched holes, as feature_polygons does
    # Any non-empty part prints, as feature_polygons keeps any footprint: a group of
    # sheds under MIN_FOOTPRINT_MM2 was dropped while its members counted as merged,
    # so they vanished from the print (2026-10-02).
    ok = (shapely.get_type_id(parts) == 3) & (shapely.area(parts) > 0)
    parts, g = parts[ok], group_ids[owner[ok]]
    gfloor = np.full(comp.max() + 1, np.inf)
    gtop = np.full(comp.max() + 1, -np.inf)
    np.minimum.at(gfloor, comp, floor)
    np.maximum.at(gtop, comp, top)
    solids = [m for m in prisms(parts, gfloor[g], gtop[g]) if m is not None]
    in_group = np.isin(comp, group_ids)
    merged[idx[in_group]] = True
    counts["merged_from"] = int(in_group.sum())
    counts["merged_into"] = len(solids)
    return solids, merged, counts


def _slab(poly: Polygon, terrain: Terrain, top_off: float, bottom_off: float) -> Mesh | None:
    """Solid between terrain+bottom_off and terrain+top_off, following the terrain.

    The top is triangulated from the outline plus the adaptive terrain's own
    vertices inside it, so the slab carries exactly the detail the terrain needed
    (flat ground stays a few large triangles) instead of a fixed-density mesh.
    Outline edges are split at the terrain's seed spacing so they do not bridge
    over a crest between two distant outline vertices.
    """
    s = terrain.scale.mm_per_px
    poly = shapely.segmentize(poly, 4.0 * s)
    tri = triangulate_polygon(poly, terrain.tin_xy, 0.25 * s)
    if tri is None:
        return None
    v2, f = tri
    ground = terrain.sample(v2[:, 0], v2[:, 1])
    top = np.column_stack([v2, ground + top_off])
    f = orient_ccw(top, f)
    return close_surface(top, f, lambda xy: terrain.sample(xy[:, 0], xy[:, 1]) + bottom_off)


def triangulate_polygon(poly: Polygon, extra: np.ndarray | None = None,
                        inset: float = 0.0) -> tuple[np.ndarray, np.ndarray] | None:
    """Triangulation of ``poly`` whose edges include its outline and holes, plus the
    ``extra`` points (N, 2) lying more than ``inset`` inside it. Returns (xy, faces) or None.

    A constrained Delaunay triangulation built from robust pieces: qhull's
    Delaunay of all the points; then every outline segment that is not an edge
    of it is recovered by re-triangulating its cavity (the triangles it crosses,
    :func:`_recover_segments`) with GEOS's polygon triangulation. No point is
    added, so by Euler's formula the face count is that of any triangulation of
    these vertices (the one Triangle used to return included). Triangles whose
    centroid lies inside the polygon are kept.

    This replaced Shewchuk's Triangle ("p" switch), which on the near-degenerate
    segments snapped outlines produce can fail with "Topological inconsistency
    after splitting a segment", or not return at all.
    """
    from scipy.spatial import Delaunay, QhullError

    # The outline is noded first: a ring touching another at a vertex that lies
    # inside the other's segment (valid), or crossing it (invalid input), would
    # leave segments no triangulation can contain.
    lines = shapely.get_parts(shapely.node(shapely.boundary(poly)))
    coords, owner = shapely.get_coordinates(lines, return_index=True)
    k = np.flatnonzero(owner[1:] == owner[:-1])
    pts, segs = [coords], [np.column_stack([k, k + 1])]
    if extra is not None and len(extra):
        inner = shapely.buffer(poly, -inset) if inset > 0 else poly
        x0, y0, x1, y1 = poly.bounds
        t = np.asarray(extra, dtype=np.float64)
        cand = t[(t[:, 0] > x0) & (t[:, 0] < x1) & (t[:, 1] > y0) & (t[:, 1] < y1)]
        if len(cand) and not inner.is_empty:
            pts.append(cand[shapely.contains_xy(inner, cand[:, 0], cand[:, 1])])
    # Duplicate vertices (a snapped hole touching its outline) become one.
    verts, inv = np.unique(np.concatenate(pts), axis=0, return_inverse=True)
    seg = inv.ravel()[np.concatenate(segs)]
    seg = np.unique(np.sort(seg[seg[:, 0] != seg[:, 1]], axis=1), axis=0)
    if len(verts) < 3 or len(seg) < 3:
        return None
    try:
        simp = Delaunay(verts).simplices.astype(np.int64)
    except (QhullError, ValueError) as exc:
        logger.debug("triangulate failed: %s", exc)
        return None
    missing = ~_has_edges(simp, seg, len(verts))
    if missing.any():
        got = _recover_segments(verts, simp, seg, missing)
        if got is None:
            return None
        verts, simp = got
    c = verts[simp].mean(axis=1)
    f = _split_flat(verts, simp[shapely.contains_xy(poly, c[:, 0], c[:, 1])])
    if not len(f):
        return None
    used, f = np.unique(f, return_inverse=True)
    return verts[used], f.reshape(-1, 3)


def _has_edges(simp: np.ndarray, seg: np.ndarray, n: int) -> np.ndarray:
    """Per segment (sorted index pairs): is it an edge of the triangles ``simp``?"""
    simp, seg = np.asarray(simp, np.int64), np.asarray(seg, np.int64)   # qhull's are int32
    e = np.sort(np.concatenate([simp[:, [0, 1]], simp[:, [1, 2]], simp[:, [2, 0]]]), axis=1)
    return np.isin(seg[:, 0] * n + seg[:, 1], e[:, 0] * n + e[:, 1])


def _recover_segments(verts: np.ndarray, simp: np.ndarray, seg: np.ndarray,
                      missing: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Make every segment an edge: the triangles a missing segment crosses are
    removed, their union cut along all segments inside it (GEOS polygonize) and
    each cell triangulated with GEOS's constrained Delaunay. Cells only have
    existing vertices as corners (segments cross neither each other, after
    noding, nor any triangle edge outside the cavity), so no point is added.
    Returns (vertices, triangles), or None if a segment is still missing."""
    tri_polys = shapely.polygons(np.concatenate([verts[simp], verts[simp][:, :1]], axis=1))
    _, hit = shapely.STRtree(tri_polys).query(shapely.linestrings(verts[seg[missing]]),
                                              predicate="crosses")
    hit = np.unique(hit)
    # The cavity's outline from indices (edges used once by its triangles): a GEOS
    # union of the triangles would drop collinear outline vertices.
    n = len(verts)
    simp = np.asarray(simp, np.int64)
    e = np.sort(np.concatenate([simp[hit][:, [0, 1]], simp[hit][:, [1, 2]], simp[hit][:, [2, 0]]]), axis=1)
    ek, counts = np.unique(e[:, 0] * n + e[:, 1], return_counts=True)
    rim = np.column_stack(np.divmod(ek[counts == 1], n))
    # ... plus every segment inside it: the missing ones and those that are edges
    # of two cavity triangles.
    inner_seg = seg[missing | np.isin(seg[:, 0] * n + seg[:, 1], ek[counts == 2])]
    linework = shapely.union_all(shapely.linestrings(verts[np.vstack([rim, inner_seg])]))
    cells = shapely.get_parts(shapely.polygonize(shapely.get_parts(linework)))
    if len(cells):
        ci, _ = shapely.STRtree(tri_polys[hit]).query(shapely.point_on_surface(cells),
                                                      predicate="intersects")
        cells = cells[np.unique(ci)]
    tris = shapely.get_parts(shapely.constrained_delaunay_triangles(cells)) if len(cells) else []
    xy = shapely.get_coordinates(tris).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
    # Corners are existing vertices, bit for bit; anything else (GEOS noded a
    # near-touch) becomes a new vertex.
    allv = np.vstack([verts, xy])
    uniq, first, inv = np.unique(allv, axis=0, return_index=True, return_inverse=True)
    inv = inv.ravel()
    remap = np.arange(len(allv))
    remap[len(verts):] = first[inv[len(verts):]]
    extra = remap[len(verts):] >= len(verts)
    if extra.any():
        logger.debug("triangulate: %d cavity corners are new vertices", int(extra.sum()))
    new = remap[len(verts):].reshape(-1, 3)
    keep = np.ones(len(simp), bool)
    keep[hit] = False
    out = np.vstack([simp[keep], new])
    if not _has_edges(out, seg, len(allv)).all():
        logger.debug("triangulate: %d outline segments not recovered", int((~_has_edges(out, seg, len(allv))).sum()))
        return None
    return allv, out


def _split_flat(xy: np.ndarray, f: np.ndarray, passes: int = 3) -> np.ndarray:
    """Remove zero-area triangles: qhull joins three collinear points of a split
    outline edge into one. For flat (a, b, c) with b between a and c, the
    triangle (a, c, d) across the long edge becomes (a, b, d) + (b, c, d) (a flip
    through b); with nobody across, the flat triangle is on the outline and is
    dropped (the outline runs a-c, straight through b's position)."""
    f = np.array(f, copy=True)
    for _ in range(passes):
        p = xy[f]
        d1, d2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
        cross = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
        scale = np.maximum(np.einsum("ij,ij->i", d1, d1), np.einsum("ij,ij->i", d2, d2))
        flat = np.flatnonzero(cross <= 1e-12 * np.maximum(scale, 1e-300))
        if not len(flat):
            return f
        drop = []
        for t in flat:
            tri = f[t]
            q = xy[tri]
            lens = [np.sum((q[(k + 1) % 3] - q[(k + 2) % 3]) ** 2) for k in range(3)]
            k = int(np.argmax(lens))                    # vertex opposite the long edge
            b, a, c = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
            other = np.flatnonzero((f == a).any(axis=1) & (f == c).any(axis=1))
            other = other[other != t]
            if len(other):
                s = other[0]
                dd = [v for v in f[s] if v != a and v != c][0]
                f[t] = [a, b, dd]
                f[s] = [b, c, dd]
            else:
                drop.append(t)
        f = np.delete(f, drop, axis=0)
    return f


def _is_flowing_water(props: dict) -> bool:
    """A river, stream or canal (line or riverbank area), not a lake or the sea."""
    if props.get("waterway"):
        return True
    return str(props.get("water") or "") in ("river", "stream", "canal", "stream_pool")


def is_part(props: dict) -> bool:
    """An OSM ``building:part`` (Simple 3D Buildings)."""
    v = props.get("building:part")
    return bool(v) and str(v).lower() not in ("no", "none", "nan")


def is_open_enclosure(poly, props: dict, inner) -> bool:
    """True for an enclosure that prints as a wall ring around a plaza, not a filled slab.

    ``poly`` is an outline whose tags make it a low-default enclosure
    (``heights.is_low_default_footprint``: a castle / fort / citywalls / courtyard
    outline, or a ruin), and ``inner`` the other footprints (buildings or
    ``building:part`` rows, same coordinate system). Those that count lie mostly (at
    least half of their own area) inside the outline and are not its twin (a copy of the
    outline itself, under :data:`ENCLOSURE_TWIN_DIFF` of its area apart, as the
    ``fortifications`` layer holds). Open means at least :data:`OPEN_ENCLOSURE_MIN_INNER`
    of them cover under :data:`OPEN_ENCLOSURE_MAX_INNER_SHARE` of the outline. An
    enclosure with nothing or little inside stays solid (Palacio de las Columnas); one
    more than half built over is a building. Granada Alcazaba: 9 towers on 23.5 % of
    4098 m2 and the rest a 3 m slab over what is a plaza.
    """
    from city2stl.heights import is_low_default_footprint

    if not is_low_default_footprint(props) or poly.area <= 0:
        return False
    inside = []
    for g in inner:
        part = g.intersection(poly)
        if part.area < 0.5 * g.area or g.symmetric_difference(poly).area < ENCLOSURE_TWIN_DIFF * poly.area:
            continue
        inside.append(part)
    if len(inside) < OPEN_ENCLOSURE_MIN_INNER:
        return False
    return shapely.union_all(inside).area < OPEN_ENCLOSURE_MAX_INNER_SHARE * poly.area


def assemble_parts(polys: list[Polygon], props: list[dict]) -> tuple[list, list, int, int]:
    """Simple 3D Buildings: where ``building:part`` features exist, they are the
    building; the outline (which carries the overall, usually tallest, height)
    only fills the area no part covers. Without this a cathedral printed as one
    block at the height of its bell tower. A leftover narrower than
    :data:`MIN_LEFTOVER_WIDTH_MM` (mean width) is dropped as a sliver, and the leftover
    of an open enclosure (:func:`is_open_enclosure`) is not printed at all.

    Returns (polygons, properties, number of parts, number of outlines trimmed).
    """
    part_idx = [k for k, pr in enumerate(props) if is_part(pr)]
    if not part_idx:
        return polys, props, 0, 0
    # Outlines whose interior overlaps a part (one vectorised query; merely
    # touching a part's wall is not overlapping), each trimmed by its own parts.
    arr = np.asarray(polys, dtype=object)
    part_arr = arr[part_idx]
    oi, pj = shapely.STRtree(part_arr).query(arr, predicate="intersects")
    is_part_k = np.zeros(len(polys), bool)
    is_part_k[part_idx] = True
    keep = ~is_part_k[oi]
    oi, pj = oi[keep], pj[keep]
    real = ~shapely.touches(arr[oi], part_arr[pj])
    oi, pj = oi[real], pj[real]
    # Each outline minus the union of its parts, all at once: the parts padded
    # into one row per outline, unioned along the row, then one difference.
    outl, first, cnt = np.unique(oi, return_index=True, return_counts=True)
    order = np.argsort(oi, kind="stable")
    grid = np.full((len(outl), int(cnt.max()) if len(cnt) else 0), None, dtype=object)
    slot = np.arange(len(oi)) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    grid[np.repeat(np.arange(len(outl)), cnt), slot] = part_arr[pj[order]]
    rest = shapely.set_precision(shapely.difference(arr[outl], shapely.union_all(grid, axis=1)),
                                 SNAP_MM)
    pieces, owner = shapely.get_parts(rest, return_index=True)
    area_p = shapely.area(pieces)
    with np.errstate(divide="ignore", invalid="ignore"):
        mean_width = 2.0 * area_p / shapely.length(pieces)
    good = ((shapely.get_type_id(pieces) == 3) & (area_p >= MIN_FOOTPRINT_MM2)
            & (mean_width >= MIN_LEFTOVER_WIDTH_MM))
    from city2stl.heights import is_low_default_footprint

    open_k = {k for k in outl.tolist() if is_low_default_footprint(props[k])
              and is_open_enclosure(arr[k], props[k], part_arr[pj[oi == k]])}
    by_outline: dict[int, list] = {}
    for g, o in zip(pieces[good], outl[owner[good]].tolist(), strict=True):
        if o not in open_k:
            by_outline.setdefault(o, []).append(g)
    trimmed_set = set(outl.tolist())
    out_p, out_pr = [], []
    for k, (poly, pr) in enumerate(zip(polys, props, strict=True)):
        if k not in trimmed_set:
            out_p.append(poly)
            out_pr.append(pr)
            continue
        for g in by_outline.get(k, []):
            out_p.append(g)
            out_pr.append(pr)
    trimmed = len(trimmed_set)
    return out_p, out_pr, len(part_idx), trimmed


TRAIL_BUILT_UP_M = 60.0   # built-up area: within this of a building
TRAIL_ROAD_M = 6.0        # "along a road": within this of a road centreline
TRAIL_MAX_SHARE = 0.5     # a trail with more of its length in town / on roads is dropped
TRAIL_SAMPLE_M = 5.0      # spacing of the points the shares are measured at


def filter_trails(features: list[dict], terrain: Terrain,
                  buildings: list[dict] | None = None,
                  roads: list[dict] | None = None) -> tuple[list[dict], dict]:
    """Trail features that are hiking trails, not town footpaths.

    ``geo2stl.trails`` already fetches only paths, tracks and signposted
    footways; a path through town is still a footpath beside the streets. A
    feature is dropped when more than ``TRAIL_MAX_SHARE`` of its length lies in
    the built-up area (within ``TRAIL_BUILT_UP_M`` of a building: a 120 m gap
    between houses is still town) or along the road network (within
    ``TRAIL_ROAD_M`` of a road centreline). Shares are measured at points every
    ``TRAIL_SAMPLE_M`` along each line; the built-up area is a distance
    transform of the buildings rasterised on the DEM grid. Areal features pass.

    Returns (kept features, ``{"trails_kept", "trails_dropped",
    "trails_in_town", "trails_along_roads"}``).
    """
    stats = {"trails_kept": len(features), "trails_dropped": 0,
             "trails_in_town": 0, "trails_along_roads": 0}
    feats = [f for f in features if f.get("geometry")]
    if not feats or not (buildings or roads):
        return features, stats
    geoms = terrain.project(shapely.from_geojson([json.dumps(f["geometry"]) for f in feats],
                                                 on_invalid="ignore"))
    tid = shapely.get_type_id(geoms)
    lines = np.flatnonzero((tid == 1) | (tid == 5))
    if not len(lines):
        return features, stats
    step = float(terrain.m_to_mm(TRAIL_SAMPLE_M))
    length = shapely.length(geoms[lines])
    n = np.maximum(2, np.ceil(length / step).astype(int) + 1)
    owner = np.repeat(np.arange(len(lines)), n)
    start = np.repeat(np.cumsum(n) - n, n)
    frac = (np.arange(len(owner)) - start) / (n[owner] - 1)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(geoms[lines][owner], frac,
                                                                normalized=True))
    in_town = np.zeros(len(lines))
    if buildings:
        from scipy.ndimage import distance_transform_edt

        bg = terrain.project(shapely.from_geojson(
            [json.dumps(f["geometry"]) for f in buildings if f.get("geometry")], on_invalid="ignore"))
        bg = bg[~shapely.is_missing(bg) & ~shapely.is_empty(bg)]
        h, w = terrain.z.shape
        sp = terrain.scale.mm_per_px
        if len(bg):
            # Cells whose centre is inside a building, plus the cell of each vertex
            # (footprints smaller than a cell).
            mask = np.zeros(h * w, bool)
            mask[terrain.cells_inside(bg)[1]] = True
            vx = shapely.get_coordinates(bg)
            mask[np.clip(np.round((h - 1) - vx[:, 1] / sp).astype(int), 0, h - 1) * w
                 + np.clip(np.round(vx[:, 0] / sp).astype(int), 0, w - 1)] = True
            mask = mask.reshape(h, w)
            dist_px = distance_transform_edt(~mask)
            built = dist_px * terrain.scale.m_per_px <= TRAIL_BUILT_UP_M
            col = np.clip(np.round(xy[:, 0] / sp).astype(int), 0, w - 1)
            row = np.clip(np.round((h - 1) - xy[:, 1] / sp).astype(int), 0, h - 1)
            in_town = np.bincount(owner, built[row, col], len(lines)) / n
    on_road = np.zeros(len(lines))
    if roads:
        rg = terrain.project(shapely.from_geojson(
            [json.dumps(f["geometry"]) for f in roads if f.get("geometry")], on_invalid="ignore"))
        rg = rg[~shapely.is_missing(rg) & ~shapely.is_empty(rg)]
        if len(rg):
            pi, _ = shapely.STRtree(rg).query(shapely.points(xy), predicate="dwithin",
                                              distance=float(terrain.m_to_mm(TRAIL_ROAD_M)))
            near = np.zeros(len(xy))
            near[np.unique(pi)] = 1.0
            on_road = np.bincount(owner, near, len(lines)) / n
    town, road = in_town > TRAIL_MAX_SHARE, on_road > TRAIL_MAX_SHARE
    drop = np.zeros(len(feats), bool)
    drop[lines[town | road]] = True
    stats.update(trails_kept=len(feats) - int(drop.sum()), trails_dropped=int(drop.sum()),
                 trails_in_town=int(town.sum()), trails_along_roads=int((road & ~town).sum()))
    return [f for f, d in zip(feats, drop, strict=True) if not d], stats


def terrain_tolerance(scale: ModelScale) -> float:
    """The terrain mesh tolerance :func:`build_on_terrain` uses by default (mm)."""
    return max(TERRAIN_MAX_ERROR_MM, 0.5 * SOURCE_VERTICAL_STEP_M * scale.z_mm_per_m)


def _polygon_constants() -> dict:
    # wall_piece_mm is read by build_layer, not feature_polygons: it is here so
    # that the solid key (built on this one) changes with it.
    return {"simplify": SIMPLIFY_TOL_MM, "snap": SNAP_MM, "min_footprint": MIN_FOOTPRINT_MM2,
            "ring_layers": list(RING_LAYERS), "wall_piece_mm": WALL_PIECE_MM}


def _polygons_key(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                  features_digest: str | None = None) -> str:
    from city2stl import model_cache as mc

    return mc.polygons_key(name, features_digest or mc.digest(features), terrain.bbox,
                           terrain.scale, terrain.z.shape, style, _polygon_constants())


def layer_polygons(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                   cache: bool = True, features_digest: str | None = None
                   ) -> tuple[list[Polygon], list[dict], dict, str]:
    """:func:`feature_polygons` through the ``city_polygons`` disk cache.

    Returns (polygons, properties, counts, cache key). The key covers the
    features, bbox, scale, DEM shape and the style fields / constants the
    polygons depend on (``city2stl.model_cache.polygons_key``); ``cache=False``
    (or ``MAP2STL_CITY_CACHE=0``) computes without reading or writing.
    """
    from city2stl import model_cache as mc

    key = _polygons_key(name, features, style, terrain, features_digest)
    use = cache and mc.enabled()
    got = mc.read_polygons(key) if use else None
    if got is not None:
        return (*got, key)
    polys, props, counts = feature_polygons(name, features, style, terrain)
    if use:
        mc.write_polygons(key, polys, props, counts)
    return polys, props, counts, key


def layer_preflight(name: str, features: list[dict], style: LayerStyle, terrain: Terrain,
                    tin_density: float = 0.0, cache: bool = True) -> dict:
    """Cheap per-layer figures for the pre-flight report, without building a solid.

    The same ``dropped`` / ``widened`` / ``clamped`` counts :func:`build_layer`
    reports (same polygons, same rules), plus ``thinnest_mm`` (narrowest printed
    footprint), ``tallest_mm`` (extruded top above the lowest ground under it),
    ``area_mm2``, ``volume_mm3`` (added, or removed for engraved / water),
    ``surface_mm2`` (extruded: roofs + walls) and
    ``faces_est``: 4 per outline vertex, plus the terrain vertices a draped slab
    carries (``tin_density`` = terrain vertices per mm²). The polygons come from
    the same disk cache the build uses (:func:`layer_polygons`).
    """
    polys, props, counts, _ = layer_polygons(name, features, style, terrain, cache)
    out: dict = {"mode": style.mode, "features": len(features), "polygons": len(polys), **counts}
    if not polys:
        return out
    arr = np.asarray(polys, dtype=object)
    area = shapely.area(arr)
    nverts = shapely.get_num_coordinates(arr)
    out["thinnest_mm"] = round(float(_widths(arr).min()), 3)
    if style.mode == "extrude":
        # Printed as drawn, not widened: the slicer may thin out or drop these.
        out["thin"] = int((_widths(arr) < style.min_width_mm).sum())
    out["area_mm2"] = round(float(area.sum()), 1)
    if style.mode == "extrude":
        polys, props, _, _ = assemble_parts(polys, props)
        arr = np.asarray(polys, dtype=object)
        z_per_m = terrain.scale.z_mm_per_m * style.height_scale
        base = np.array([min_height_from_tags(p) for p in props]) * z_per_m
        cap = _slender_cap(arr, props, style)
        height = np.array([float(p.get("height_m") or 10.0) for p in props]) * z_per_m
        out["clamped"] = int((height - base > cap).sum())
        if name in RING_LAYERS:   # as build_layer: ground-following pieces
            polys, owner = split_on_ground(polys)
            arr = np.asarray(polys, dtype=object)
            base, cap, height = base[owner], cap[owner], height[owner]
        lo, hi = terrain.ranges_under(polys)
        if name in PAD_LAYERS:
            hi = np.where(base > 0, hi, terrain.seats(polys, hi))
        # As in _roofed: never above base + cap, never thinner than min_height_mm.
        total = np.maximum(np.minimum(height, base + cap), style.min_height_mm)
        out["tallest_mm"] = round(float((hi - lo + total).max()), 2)
        # Above the ground: a part on a tower from base up, a building from its skirt.
        above = np.where(base > 0, total - base, total + (hi - lo) / 2)
        out["volume_mm3"] = round(float((shapely.area(arr) * above).sum()), 1)
        out["surface_mm2"] = round(float((shapely.area(arr) + shapely.length(arr) * above).sum()), 1)
        out["faces_est"] = int(4 * shapely.get_num_coordinates(arr).sum())
    else:
        sign = 1.0 if style.mode == "raised" else -1.0
        out["volume_mm3"] = round(sign * float(area.sum()) * style.offset_mm, 1)
        out["faces_est"] = int(4 * (nverts.sum() + tin_density * area.sum()))
    return out


def _slender_cap(arr, props, style) -> np.ndarray:
    """Per-feature height cap (mm above its base): ``max_slenderness`` x width, or no cap.

    Parts whose height came from a landmark override (``height_source == "landmark"``) are
    not capped: their heights are surveyed or published, and a buttress or turret is held up
    by the building it belongs to rather than standing alone.
    """
    if style.max_slenderness <= 0 or not len(arr):
        return np.full(len(arr), np.inf)
    cap = style.max_slenderness * _widths(arr)
    exempt = np.array([p.get("height_source") == "landmark" for p in props], bool)
    return np.where(exempt, np.inf, cap)


def build_layer(name: str, features: list[dict], style: LayerStyle,
                terrain: Terrain, landmarks: LandmarkPlan | None = None,
                polygons: tuple[list, list, dict] | None = None) -> tuple[list[Mesh], dict]:
    """Solids for one layer, plus counts for the report.

    ``landmarks`` (extrude layers): overridden buildings are swapped for their
    override solids before parts are assembled (``city2stl.landmarks``).
    ``polygons``: the layer's ``feature_polygons`` result, when the caller has it
    (e.g. from :func:`layer_polygons`' cache).
    Extrude layers merge flat roofs printing at the same layer
    (:func:`merge_flat_roofs`; ``merged_from`` / ``merged_into`` in the counts).
    ``RING_LAYERS`` (walls, fortifications) are extruded in ground-following
    pieces (:func:`split_on_ground`; ``pieces`` in the counts), each keeping its
    wall's height and slenderness cap.
    """
    polys, props, counts = polygons if polygons is not None else         feature_polygons(name, features, style, terrain)
    stats = {"features": len(features), "polygons": len(polys), **counts}
    solids: list[Mesh] = []
    if style.mode == "extrude":
        if landmarks:
            n_before = len(polys)
            polys, props, solids = landmarks.take(name, polys, props, terrain, style)
            if n_before != len(polys):
                stats["landmark_replaced"] = n_before - len(polys)
        polys, props, stats["parts"], stats["outlines_replaced"] = assemble_parts(polys, props)
        z_per_m = terrain.scale.z_mm_per_m * style.height_scale
        base = np.array([min_height_from_tags(p) for p in props]) * z_per_m
        cap = _slender_cap(np.asarray(polys, dtype=object), props, style)
        # The slenderness rule applies to each solid's own extent: a spire part
        # stands on its tower, not on the ground.
        want = np.array([float(p.get("height_m") or 10.0) for p in props]) * z_per_m - base
        stats["clamped"] = int((want > cap).sum())
        if name in RING_LAYERS:
            # Pieces keep the whole wall's cap: a sliver cut at a cell corner is
            # not a slender solid of its own.
            polys, owner = split_on_ground(polys)
            props, base, cap = [props[k] for k in owner], base[owner], cap[owner]
            stats["pieces"] = len(polys)
        lo, hi = terrain.ranges_under(polys)
        if name in PAD_LAYERS:
            # A padded building: top from its own lowest ground. A part on a tower keeps
            # the ground under it, which the tower's pad levelled.
            hi = np.where(base > 0, hi, terrain.seats(polys, hi))
        merged_solids, merged, mstats = merge_flat_roofs(
            polys, props, lo, hi, base, cap, z_per_m, style, terrain.rect)
        stats.update(mstats)
        solids.extend(merged_solids)
        # As _roofed: floor on the tower for a part, the skirt otherwise; flat
        # roofs as prisms in one vectorised pass, other roofs one by one.
        z_floor = np.where(base > 0, hi + base, np.maximum(lo - 0.2, 0.0))
        base_m = base / z_per_m if z_per_m > 0 else np.zeros(len(base))
        height = np.array([_part_height_m(float(p.get("height_m") or 10.0), float(b))
                           for p, b in zip(props, base_m, strict=True)])
        top = hi + np.maximum(np.minimum(height * z_per_m, base + cap), style.min_height_mm)
        rest = np.flatnonzero(~merged)
        flat = np.array([_roof(props[k], height[k], z_per_m, base_m[k])[0] == "flat"
                         for k in rest], bool)
        fk = rest[flat] if len(rest) else rest
        built = list(prisms(np.asarray(polys, dtype=object)[fk], z_floor[fk], top[fk]))
        solids.extend(m for m in built if m is not None)
        dropped_parts = sum(m is None for m in built)
        pitched = rest[~flat] if len(rest) else rest
        jobs = [(polys[k], props[k], float(z_floor[k]), float(hi[k]), float(base[k] + cap[k]),
                 float(base[k])) for k in pitched]
        for got in roofed_many(jobs, style, z_per_m):   # disk-cached, misses in worker processes
            solids.extend(got)
            dropped_parts += not got
        if dropped_parts:
            stats["dropped"] = stats.get("dropped", 0) + dropped_parts
            logger.warning("layer %s: %d building(s) produced no solid", name, dropped_parts)
    elif style.mode == "water":
        # Standing water (lakes, reservoirs, the sea) is cut flat below its lowest
        # shore; flowing water follows the valley floor. Cut flat, a river on a
        # slope became a trench down to its lowest point along the whole course.
        lo, hi = terrain.ranges_under(polys)
        for poly, pr, l_, h_ in zip(polys, props, lo, hi, strict=True):
            if _is_flowing_water(pr):
                m = _slab(poly, terrain, 1.0, -style.offset_mm)
            else:
                m = prism(poly, max(l_ - style.offset_mm, 0.1), h_ + 1.0)
            if m is not None:
                solids.append(m)
    else:
        top, bottom = ((style.offset_mm, -1.0) if style.mode == "raised"
                       else (1.0, -style.offset_mm))
        if style.mode == "engraved" and style.depth_step_mm > 0:
            # Per-feature depth (vector rivers): one group per depth class, each cut
            # that deep. Classes overlap where a tributary meets its river; the
            # layer union keeps the deeper cut there.
            groups = depth_classes(props, style.depth_step_mm, style.offset_mm)
            stats["depth_classes_mm"] = sorted(groups)
        else:
            groups = {-bottom if style.mode == "engraved" else 0.0: list(range(len(polys)))}
        stats["slabs"] = 0
        for depth, idx in sorted(groups.items()):
            group = [polys[k] for k in idx]
            # One slab per connected area: overlapping or touching features (a road
            # network) would otherwise each carry walls and a bottom inside the others.
            if len(group) > 1:
                merged = shapely.set_precision(union_polygons(group), SNAP_MM)
                group = [p for p in shapely.get_parts(merged)
                         if p.geom_type == "Polygon" and p.area >= MIN_FOOTPRINT_MM2]
            stats["slabs"] += len(group)
            for poly in group:
                m = _slab(poly, terrain, top, bottom if style.mode == "raised" else -depth)
                if m is not None:
                    solids.append(m)
    stats["solids"] = len(solids)
    return solids, stats


def depth_classes(props: list[dict], step_mm: float, default_mm: float) -> dict[float, list[int]]:
    """{class depth (mm): feature indices}: each feature's ``depth_mm`` (else
    *default_mm*) rounded to a multiple of *step_mm*, never under one step."""
    groups: dict[float, list[int]] = {}
    for k, pr in enumerate(props):
        try:
            d = float(pr.get("depth_mm", default_mm))
        except (TypeError, ValueError):
            d = default_mm
        cls = round(max(round(d / step_mm), 1) * step_mm, 6)
        groups.setdefault(cls, []).append(k)
    return groups


def union_polygons(polys: Sequence[Polygon], tile_mm: float = TILED_UNION_TILE_MM,
                   workers: int = 4):
    """``shapely.union_all`` of *polys*, in threaded tiles above :data:`TILED_UNION_MIN`.

    Polygons are binned by centroid into *tile_mm* cells, each cell united on its
    own, then 2 x 2 blocks of cells merged level by level until one is left. GEOS
    releases the GIL, so the cells unite in parallel; the last merges are serial
    when the network is one connected blob, which caps the gain (31 s -> 21 s on
    100k synthetic reaches, 2026-10-17).
    """
    arr = np.asarray(polys, dtype=object)
    if len(arr) < TILED_UNION_MIN:
        return shapely.union_all(arr)
    from concurrent.futures import ThreadPoolExecutor

    c = shapely.get_coordinates(shapely.centroid(arr))
    ix = (c[:, 0] // tile_mm).astype(np.int64)
    iy = (c[:, 1] // tile_mm).astype(np.int64)
    # From 0: with negative cells, -1 // 2 == -1 never merges into cell 0 and the
    # level loop below would not end.
    ix -= ix.min()
    iy -= iy.min()
    cells: dict[tuple[int, int], list[int]] = {}
    for k, key in enumerate(zip(ix.tolist(), iy.tolist(), strict=True)):
        cells.setdefault(key, []).append(k)
    with ThreadPoolExecutor(workers) as ex:
        keys = list(cells)
        cur = dict(zip(keys, ex.map(shapely.union_all, [arr[cells[k]] for k in keys]),
                       strict=True))
        while len(cur) > 1:
            nxt: dict[tuple[int, int], list] = {}
            for (a, b), g in cur.items():
                nxt.setdefault((a // 2, b // 2), []).append(g)
            keys = list(nxt)
            cur = dict(zip(keys, ex.map(
                lambda gs: shapely.union_all(np.asarray(gs, dtype=object)),
                [nxt[k] for k in keys]), strict=True))
    return next(iter(cur.values()))


def _layer_solid(name: str, feats: list[dict], style: LayerStyle, terrain: Terrain,
                 plan: LandmarkPlan | None, terrain_digest: str, cache: bool
                 ) -> tuple[mf.Manifold | None, dict, str]:
    """One layer's union solid, report block and cache key (``city_solids`` cache).

    The key adds to the polygon key the whole style, the terrain heightfield and
    the landmark overrides the layer depends on: the overrides themselves for
    buildings, the footprints they replaced for later extrude layers (which drop
    features inside them), nothing otherwise. A buildings hit restores the
    plan's footprints and report, which later layers and the report read.
    """
    from city2stl import model_cache as mc

    t0 = time.perf_counter()
    fd = mc.digest(feats)
    pkey = _polygons_key(name, feats, style, terrain, fd)
    lm = None
    if plan and style.mode == "extrude":
        lm = (mc.overrides_digest(plan.overrides) if name == "buildings"
              else mc.footprints_digest(plan.footprints))
    key = mc.solid_key(pkey, style, terrain_digest, lm) if cache else ""
    hit = mc.read_mesh(mc.NS_SOLIDS, key) if cache else None
    if hit is not None:
        v, f, meta = hit
        if plan is not None and name == "buildings" and meta.get("landmarks"):
            plan.footprints.update({oid: shapely.from_wkb(w)
                                    for oid, w in meta["landmarks"]["footprints"].items()})
            plan.report.update(meta["landmarks"]["report"])
        u = to_manifold(v, f, strict=False) if len(f) else None
        rep = {**meta["report"], "cached": True,
               "seconds": {"geometry": 0.0, "union": round(time.perf_counter() - t0, 2)}}
        return u, rep, key
    polys = layer_polygons(name, feats, style, terrain, cache, fd)
    t1 = time.perf_counter()
    solids, stats = build_layer(name, feats, style, terrain, plan, polygons=polys[:3])
    t2 = time.perf_counter()
    u, rejected = union(solids)
    rep = {**stats, "rejected": rejected}
    if cache:
        meta = {"report": rep}
        if plan is not None and name == "buildings":
            meta["landmarks"] = {"footprints": {oid: shapely.to_wkb(fp, hex=True)
                                                for oid, fp in plan.footprints.items()},
                                 "report": plan.report}
        v, f = from_manifold(u) if u is not None else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))
        mc.write_mesh(mc.NS_SOLIDS, key, v, f, meta)
    rep = {**rep, "seconds": {"polygons": round(t1 - t0, 2), "geometry": round(t2 - t1, 2),
                              "union": round(time.perf_counter() - t2, 2)}}
    return u, rep, key


TREE_CLEAR_LAYERS = ("walls", "fortifications", "towers")   # canopy keeps clear of these


def _wall_keepout(layers_geojson: dict, styles: dict, terrain: Terrain, cache: bool):
    """The 2D zone (model mm) where canopy is removed: the footprints of the enabled
    ``TREE_CLEAR_LAYERS`` as printed (walls widened to the minimum width), grown by
    ``canopy.wall_clearance_mm``. None when no such layer is on the model."""
    from city2stl import canopy as cn

    polys: list = []
    for name in TREE_CLEAR_LAYERS:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or not feats:
            continue
        polys += layer_polygons(name, feats, style, terrain, cache)[0]
    if not polys:
        return None
    zone = shapely.buffer(union_polygons(polys), cn.wall_clearance_mm(terrain.mm_per_m))
    return None if zone.is_empty else zone


def _canopy_solid(canopy, terrain: Terrain, style: LayerStyle, terrain_digest: str,
                  cache: bool, clear=None) -> tuple[mf.Manifold | None, dict, str]:
    """The ``trees`` layer's union solid, report block and cache key (``city_solids`` cache).

    ``clear``: the keep-out from :func:`_wall_keepout`, cut from the canopy in 2D.
    """
    from city2stl import canopy as cn
    from city2stl import model_cache as mc

    clear_key = shapely.to_wkb(clear).hex() if clear is not None else ""
    key = (mc.digest(mc.MODEL_CACHE_VERSION, "trees", cn.CANOPY_VERSION, canopy.digest(),
                     terrain_digest, terrain.scale.mm_per_px, terrain.scale.z_mm_per_m,
                     terrain.bbox, style.enabled, clear_key) if cache else "")
    hit = mc.read_mesh(mc.NS_SOLIDS, key) if cache else None
    if hit is not None:
        v, f, meta = hit
        return (to_manifold(v, f, strict=False) if len(f) else None),             {**meta["report"], "cached": True}, key
    solids, stats = cn.canopy_solids(canopy, terrain, terrain.scale.z_mm_per_m, clear)
    u, rejected = union(solids)
    rep = {**stats, "rejected": rejected, "provider": canopy.provider, "preview": canopy.preview,
           "canopy_ha": canopy.stats.get("mask_ha")}
    if cache:
        v, f = from_manifold(u) if u is not None else (np.zeros((0, 3)), np.zeros((0, 3), np.int64))
        mc.write_mesh(mc.NS_SOLIDS, key, v, f, {"report": rep})
    return u, rep, key


def _clear_canopy_under(u: mf.Manifold, key: str, feats: list[dict], style: LayerStyle,
                        terrain: Terrain, cache: bool) -> tuple[mf.Manifold, str]:
    """The canopy union ``u`` without the columns above a cut-in layer's footprints.

    A groove cut 0.6 mm into the ground only removes the first millimetre above it, so a
    crown 10 mm tall would overhang it. The footprints are extruded over the whole model
    height and subtracted from the canopy (the canopy mask itself is not touched).
    Returns (solid, cache key) -- the key covers the canopy key and the footprints.
    """
    from city2stl import model_cache as mc

    polys, _props, _counts, pkey = layer_polygons("trails", feats, style, terrain, cache)
    if not polys:
        return u, key
    ckey = mc.digest(mc.MODEL_CACHE_VERSION, "trees-clear", key, pkey) if cache else ""
    hit = mc.read_mesh(mc.NS_SOLIDS, ckey) if cache else None
    if hit is not None:
        v, f, _meta = hit
        return (to_manifold(v, f, strict=False) if len(f) else u), ckey
    merged = shapely.set_precision(union_polygons(polys), SNAP_MM)
    lo, hi = float(np.min(terrain.z)) - 1.0, float(np.max(terrain.z)) + 100.0
    cols = [prism(p, lo, hi) for p in shapely.get_parts(merged) if p.geom_type == "Polygon"]
    tall, _ = union([c for c in cols if c is not None])
    out = u - tall if tall is not None else u
    if cache:
        v, f = from_manifold(out)
        mc.write_mesh(mc.NS_SOLIDS, ckey, v, f, {"report": {}})
    return out, ckey


def viewer_parts(model: CityModel, pad_mm: float = 0.02) -> dict[str, trimesh.Trimesh]:
    """``model.parts`` for the Extrude viewer, with the cut-in regions split out of the terrain.

    Trails cut into the ground and water carved out of it have no solid of their own, so
    the Layers view would show them as terrain. The terrain faces whose centre lies in a
    cut footprint (the groove floor and walls) move to a part named ``trails`` / ``water``,
    which the viewer's palette, legend and switches already know. The printed STL / 3MF is
    unaffected: the face counts of the pieces add up to the terrain's.
    """
    parts = dict(model.parts)
    terr = parts.get("terrain")
    if terr is None or not model.cut_sources or not len(terr.faces):
        return parts
    v = np.asarray(terr.vertices, np.float64)
    f = np.asarray(terr.faces, np.int64)
    tri = v[f]
    cx, cy = tri[:, :, 0].mean(1), tri[:, :, 1].mean(1)
    # Side walls of the block (all three corners on one edge) and the underside are not groove.
    free = tri[:, :, 2].mean(1) > v[:, 2].min() + 1e-6
    for axis in (0, 1):
        lo_, hi_ = v[:, axis].min(), v[:, axis].max()
        free &= ~(np.all(np.abs(tri[:, :, axis] - lo_) < 1e-3, 1)
                  | np.all(np.abs(tri[:, :, axis] - hi_) < 1e-3, 1))
    nz = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])[:, 2]
    free &= nz > -1e-9
    taken = np.zeros(len(f), bool)
    pieces: dict[str, np.ndarray] = {}
    for group in ("trails", "water"):
        src = model.cut_sources.get(group)
        if src is None:
            continue
        polys = [p for p in src() if p is not None and not p.is_empty]
        if not polys:
            continue
        area = shapely.buffer(shapely.union_all(polys), pad_mm)
        sel = free & ~taken
        sel[sel] = shapely.contains_xy(area, cx[sel], cy[sel])
        if sel.any():
            pieces[group] = sel
            taken |= sel
    if not pieces:
        return parts

    def sub(mask: np.ndarray) -> trimesh.Trimesh:
        used, inv = np.unique(f[mask], return_inverse=True)
        return trimesh.Trimesh(v[used], inv.reshape(-1, 3), process=False)

    parts["terrain"] = sub(~taken)
    for group, sel in pieces.items():
        parts[group] = sub(sel)
    return parts


# ---------------------------------------------------------------------------
# Boolean assembly
# ---------------------------------------------------------------------------

def _manifold(mesh: Mesh) -> mf.Manifold:
    return to_manifold(*mesh, strict=False)


CONTACT_SPLIT_MM = 1e-3   # separation given to solids that touch at a point or edge


def _to_trimesh(m: mf.Manifold) -> trimesh.Trimesh:
    v, f = from_manifold(m)
    return trimesh.Trimesh(_separate_contacts(v, f), f, process=False)


def _separate_contacts(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    """Pull apart vertices that share a position (solids touching at a corner/edge).

    manifold3d keeps such contacts as distinct vertices, so its mesh is closed, but
    STL has no indices: any reader welds them back into edges used four times.
    Moving each copy ``CONTACT_SPLIT_MM`` towards its own faces (far below print
    resolution) keeps the file watertight after welding.
    """
    # Compared as STL stores them (float32): positions that differ only below
    # that precision are welded by every reader too. Grouped by a lexsort of the
    # float32 bit patterns (+0.0 folds -0.0 into 0.0): np.unique(axis=0) sorted
    # the rows as void records, 5x slower on a 1 M-vertex model.
    if not len(v):
        return v
    b = (v.astype(np.float32) + np.float32(0.0)).view(np.uint32)
    order = np.lexsort((b[:, 2], b[:, 1], b[:, 0]))
    sb = b[order]
    new = np.ones(len(sb), bool)
    new[1:] = (sb[1:] != sb[:-1]).any(axis=1)
    inv = np.empty(len(v), np.int64)
    inv[order] = np.cumsum(new) - 1
    dup = np.bincount(inv)[inv] > 1
    if not dup.any():
        return v
    # Mean centre of each duplicated vertex's triangle fan (only those faces).
    touch = f[dup[f].any(axis=1)]
    tri_c = v[touch].mean(axis=1)
    ids = touch.ravel()
    n = np.bincount(ids, minlength=len(v))
    centre = np.column_stack([np.bincount(ids, weights=np.repeat(tri_c[:, k], 3), minlength=len(v))
                              for k in range(3)])
    d = centre[dup] / np.maximum(n[dup], 1)[:, None] - v[dup]
    d /= np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
    # Copies whose fans point the same way would land together again: the k-th
    # copy of a position moves (k + 1) steps.
    group = inv[dup]
    order = np.argsort(group, kind="stable")
    first = np.searchsorted(group[order], group[order])
    rank = np.empty(len(group), np.int64)
    rank[order] = np.arange(len(group)) - first
    out = v.copy()
    out[dup] += (CONTACT_SPLIT_MM * (rank + 1))[:, None] * d
    return out


def welded_watertight(mesh: trimesh.Trimesh) -> bool:
    """Watertight as an STL reader sees it: coincident vertices merged."""
    w = trimesh.Trimesh(mesh.vertices, mesh.faces, process=True)
    return bool(w.is_watertight)


def _signed_volume(v: np.ndarray, f: np.ndarray) -> float:
    t = v[f]
    return float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)


def lossless_simplify(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Merge coplanar regions without moving any surface (numpy2stl, verified here).

    Flat roofs, walls, the base and flat ground collapse to few triangles; the
    result keeps only original vertices. Returns the input if the check fails.
    """
    from numpy2stl.processing.simplify import simplify_mesh_surfaces

    v = np.asarray(mesh.vertices)
    f0 = np.asarray(mesh.faces)
    faces = simplify_mesh_surfaces(v, f0)
    # Closed = every edge used an even number of times. Solids that touch along an
    # edge (a building flush with a wall) share it four times once coincident
    # vertices are welded - exactly as they do in any STL - which is not a hole.
    # Checked on the index arrays (1-D edge keys, signed-volume sum): trimesh's
    # edges/volume properties cost more than the simplification itself.
    e = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1).astype(np.int64)
    _, uses = np.unique(e[:, 0] * len(v) + e[:, 1], return_counts=True)
    if not (uses % 2).any() and math.isclose(_signed_volume(v, faces), _signed_volume(v, f0),
                                             rel_tol=1e-6):
        out = trimesh.Trimesh(v, faces, process=False)
        out.remove_unreferenced_vertices()
        return out
    logger.warning("lossless simplification failed its check; keeping the full mesh")
    return mesh


@dataclass
class CityModel:
    merged: trimesh.Trimesh
    parts: dict[str, trimesh.Trimesh]
    scale: ModelScale
    report: dict
    # Viewer only: {"trails" | "water": zero-argument callable -> the footprints (mm) of the
    # layers cut into the terrain}; see :func:`viewer_parts`.
    cut_sources: dict = field(default_factory=dict)


def build_city_model(
    dem_m: np.ndarray,
    bbox: dict,
    layers_geojson: dict[str, dict],
    *,
    mm_per_px: float = 1.0,
    z_mode: Literal["auto", "true", "fit"] = "auto",
    exaggeration: float = 1.0,
    fit_height_mm: float = 30.0,
    base_mm: float = 5.0,
    median_size: int = 3,
    terrain_max_error_mm: float | None = None,
    simplify: bool = True,
    layer_overrides: dict | None = None,
    landmark_overrides: dict | None = None,
    cache: bool = True,
    trail_context: dict | None = None,
    canopy=None,
    level_ground: bool = False,
) -> CityModel:
    """Terrain from ``dem_m`` (metres, row 0 north, already projected like the
    app's DEM) plus the OSM layers in ``layers_geojson`` ({layer: FeatureCollection}).

    Convenience for callers holding a plain DEM: the terrain stage here is only the
    median filter and the scale. The app runs its own terrain stage (composite,
    edits, sea-level cap, label, contours) and calls :func:`build_on_terrain`.
    """
    dem = prepare_dem(dem_m, median_size)
    scale = choose_scale(bbox, dem.shape, float(dem.min()), float(dem.max()),
                         mm_per_px=mm_per_px, z_mode=z_mode, exaggeration=exaggeration,
                         fit_height_mm=fit_height_mm, base_mm=base_mm)
    return build_on_terrain(scale.z_mm(dem), bbox, scale, layers_geojson,
                            terrain_max_error_mm=terrain_max_error_mm, simplify=simplify,
                            layer_overrides=layer_overrides,
                            landmark_overrides=landmark_overrides, cache=cache,
                            trail_context=trail_context, canopy=canopy,
                            level_ground=level_ground)


#: Layers whose OSM query also returns features the buildings layer already has
#: (a cathedral is ``building=cathedral`` and ``amenity=place_of_worship``).
BUILDING_COPY_LAYERS = ("churches", "towers", "fortifications")


def _polygons(feats: list[dict]) -> tuple[list[int], np.ndarray]:
    """Indices and valid shapely geometries of the polygonal features (others skipped)."""
    idx, geoms = [], []
    for i, f in enumerate(feats):
        g = (f or {}).get("geometry") or {}
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        try:
            geoms.append(shapely.geometry.shape(g))
        except (ValueError, TypeError, AttributeError):
            continue
        idx.append(i)
    arr = shapely.make_valid(np.asarray(geoms, dtype=object)) if geoms else np.empty(0, object)
    keep = ~shapely.is_empty(arr) & (shapely.area(arr) > 0) if len(arr) else np.zeros(0, bool)
    return [i for i, k in zip(idx, keep, strict=True) if k], arr[keep]


def building_cover(building_feats: list[dict]) -> shapely.STRtree | None:
    """Spatial index of the buildings layer's footprints for :func:`drop_building_copies`."""
    _, geoms = _polygons(building_feats)
    return shapely.STRtree(geoms) if len(geoms) else None


def drop_building_copies(feats: list[dict], cover: shapely.STRtree | None) -> tuple[list[dict], int]:
    """Drop the polygons in ``feats`` that lie at least ``REPLACE_OVERLAP`` inside buildings.

    The ``churches``, ``towers`` and ``fortifications`` queries return the same
    outlines the buildings layer has, but with only a name and no ``building:part``
    data. Extruded on their own they become one flat block at the outline's height
    that swallows the building's parts (Granada Cathedral: a 45 m slab over 41
    parts of 16.5 to 50 m). The buildings layer draws those footprints properly,
    so these layers keep only what it lacks. Lines and points are kept. An open
    enclosure (:func:`is_open_enclosure`: Alcazaba, a plaza with towers on under half
    of it) is kept too: its fortifications copy prints as the wall ring while
    ``assemble_parts`` leaves the plaza unfilled. Same rule
    as ``city2stl.landmarks.LandmarkPlan.take``. ``cover`` comes from
    :func:`building_cover`. Returns the kept features and how many were dropped.
    """
    from city2stl.heights import is_low_default_footprint
    from city2stl.landmarks import REPLACE_OVERLAP

    if cover is None or not feats:
        return feats, 0
    idx, geoms = _polygons(feats)
    drop = set()
    for i, g in zip(idx, geoms, strict=True):
        hits = cover.query(g, predicate="intersects")
        if not len(hits):
            continue
        props = (feats[i] or {}).get("properties") or {}
        if (is_low_default_footprint(props)
                and is_open_enclosure(g, props, cover.geometries[hits])):
            continue   # kept: RING_LAYERS draws its wall ring; the buildings layer prints no slab
        try:
            inside = shapely.area(shapely.intersection(g, shapely.union_all(cover.geometries[hits])))
        except shapely.errors.GEOSException:
            continue
        if inside >= REPLACE_OVERLAP * g.area:
            drop.add(i)
    return [f for i, f in enumerate(feats) if i not in drop], len(drop)


# Level ground under buildings (F-PLINTH). Each building on a slope gets a level pad at
# the lowest ground under its footprint: the terrain heightfield is cut down there before
# anything is built on it, and build_layer seats the building on that level
# (Terrain.seats), so the top is pad + height and the wall is the true height on every
# side. Draped layers (roads, green) sample the same terrace. Pads are per building: in a
# hill town's touching rows a shared pad at the block's lowest level sank most houses
# past the cap, and they fell back to the highest-ground seating (Albaicín, 2026-12-23).
PAD_LAYERS = ("buildings", "churches", "towers")   # extruded, not RING_LAYERS
PAD_MAX_DROP_MM = 3.0     # a building on a bigger drop keeps the buried skirt (no pit)


def _patch_corner_cells(terrain: Terrain, polys: Sequence[Polygon]
                        ) -> tuple[np.ndarray, np.ndarray]:
    """(polygon index, flat DEM index) of every DEM cell that is a corner of a bilinear
    patch (the square between four cell centres) touching the polygon: exactly the cells
    :meth:`Terrain.sample` mixes anywhere inside it. Flatten these and the ground is
    level under the whole footprint, vertices and cell centres alike."""
    h, w = terrain.z.shape
    s = terrain.scale.mm_per_px
    arr = np.asarray(polys, dtype=object)
    b = shapely.bounds(arr)
    ok = np.isfinite(b).all(axis=1)
    b = np.where(ok[:, None], b, 0.0)
    j0 = np.clip(np.floor(b[:, 0] / s), 0, w - 2).astype(np.int64)
    j1 = np.clip(np.floor(b[:, 2] / s), 0, w - 2).astype(np.int64)
    i0 = np.clip(np.floor((h - 1) - b[:, 3] / s), 0, h - 2).astype(np.int64)
    i1 = np.clip(np.floor((h - 1) - b[:, 1] / s), 0, h - 2).astype(np.int64)
    nj = np.where(ok, j1 - j0 + 1, 0)
    ni = np.where(ok, i1 - i0 + 1, 0)
    cnt = nj * ni
    total = int(cnt.sum())
    if not total:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    k = np.repeat(np.arange(len(arr), dtype=np.int64), cnt)   # int64: k * (h * w) overflows int32
    r = np.arange(total, dtype=np.int64) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    pi = i0[k] + r // nj[k]
    pj = j0[k] + r % nj[k]
    patch = shapely.box(pj * s, (h - 2 - pi) * s, (pj + 1) * s, (h - 1 - pi) * s)
    shapely.prepare(arr)
    hit = shapely.intersects(arr[k], patch)
    k, pi, pj = k[hit], pi[hit], pj[hit]
    kk = np.concatenate([k, k, k, k])
    cells = np.concatenate([pi * w + pj, (pi + 1) * w + pj, pi * w + pj + 1, (pi + 1) * w + pj + 1])
    pair = np.unique(kk * (h * w) + cells)
    return pair // (h * w), pair % (h * w)


def level_pads(terrain: Terrain, polys: Sequence[Polygon], min_drop_mm: float,
               max_drop_mm: float = PAD_MAX_DROP_MM) -> tuple[np.ndarray, dict]:
    """The terrain heightfield with a level pad under every building that needs one.

    A building needs a pad when the ground under its footprint drops by at least
    ``min_drop_mm`` (one print layer) and at most ``max_drop_mm``; the pad level is the
    lowest ground under it. A DEM cell under two pads takes the lower level, so no pad
    rises above its building's level anywhere under the footprint; the building's top
    comes from that level (:meth:`Terrain.seats`), not from the terrain after padding,
    which a lower neighbour may have cut into. Returns (new z, counts).
    """
    n = len(polys)
    z = terrain.z.copy()
    stats = {"candidates": 0, "pads": 0, "capped": 0, "mean_drop_mm": 0.0, "max_drop_mm": 0.0}
    if not n:
        return z, stats
    lo, hi = terrain.ranges_under(polys)
    drop = hi - lo
    cand = np.isfinite(drop) & (drop >= min_drop_mm)
    sel = cand & (drop <= max_drop_mm)
    stats.update(candidates=int(cand.sum()), capped=int(cand.sum() - sel.sum()))
    if not sel.any():
        return z, stats
    idx = np.flatnonzero(sel)
    k, cell = _patch_corner_cells(terrain, np.asarray(polys, dtype=object)[idx])
    level = np.full(z.size, np.inf)
    np.minimum.at(level, cell, lo[idx[k]])
    z.ravel()[cell] = level[cell]
    stats.update(pads=int(sel.sum()), mean_drop_mm=round(float(drop[sel].mean()), 3),
                 max_drop_mm=round(float(drop[sel].max()), 3))
    return z, stats


def _pad_polygons(terrain: Terrain, layers_geojson: dict, styles: dict[str, LayerStyle],
                  skip_ids: set[str], cache: bool) -> list[Polygon]:
    """Footprints of the pad layers as ``build_layer`` extrudes them (parts standing on a
    tower and landmark-replaced buildings excluded)."""
    out: list[Polygon] = []
    for name in PAD_LAYERS:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or style.mode != "extrude" or not feats:
            continue
        polys, props, _, _ = layer_polygons(name, feats, style, terrain, cache)
        polys, props, _, _ = assemble_parts(polys, props)
        out.extend(p for p, pr in zip(polys, props, strict=True)
                   if min_height_from_tags(pr) <= 0 and str(pr.get("osm_id") or "") not in skip_ids)
    return out


def build_on_terrain(
    z_mm: np.ndarray,
    bbox: dict | None,
    scale: ModelScale,
    layers_geojson: dict[str, dict],
    *,
    terrain_max_error_mm: float | None = None,
    simplify: bool = True,
    layer_overrides: dict | None = None,
    landmark_overrides: dict | None = None,
    cache: bool = True,
    trail_context: dict | None = None,
    canopy=None,
    level_ground: bool = False,
    progress=None,
) -> CityModel:
    """The feature stage: OSM layers on a finished terrain heightfield.

    ``z_mm`` is the terrain top surface in model mm (row 0 north, base included),
    as produced by the terrain stage with ``scale``. With no layers this is the
    terrain-only model every mesh export uses. ``bbox`` is needed only to place
    features.

    ``level_ground`` (F-PLINTH): flatten the terrain under every building that stands
    on a slope to a pad at its lowest ground (:func:`level_pads`), so the building top is
    pad + height. False (default here; the city export defaults to True): the old seating,
    top from the highest ground with a buried skirt. The report's ``level_ground`` block
    counts the pads.

    ``landmark_overrides``: ``{osm_id: LandmarkOverride}`` from
    ``city2stl.landmarks.resolve_overrides`` -- those buildings are replaced by an
    uploaded mesh or a surveyed nDSM solid; the report's ``landmarks`` block says
    which were applied and why any was not.

    ``progress(fraction, message)`` (optional): called with 0..1 before the terrain, each
    layer's solid, the assembly and the simplification. It may raise to stop the build
    (the city task raises ``FetchCancelled`` when its job was cancelled), so a cancel
    takes effect between layers.

    ``cache``: the terrain solid, each layer's polygons and each layer's union
    solid are read from / written to the disk caches of ``city2stl.model_cache``
    (keyed by digests of everything they depend on), so a rebuild with unchanged
    inputs skips all layer geometry and changing one input rebuilds only what it
    touches. Each layer's report says ``"cached": true`` when it was a hit.
    Disabled by ``cache=False`` or ``MAP2STL_CITY_CACHE=0``.

    Trails (when enabled) are first cut to hiking trails outside town
    (:func:`filter_trails`) using the buildings and roads in ``layers_geojson``,
    else in ``trail_context`` ({layer: FeatureCollection}: layers that are not
    built but still say where the town is); the trails report carries
    ``trails_kept`` / ``trails_dropped``.
    """
    from city2stl import model_cache as mc

    def _step(frac: float, message: str) -> None:
        if progress is not None:
            progress(min(max(frac, 0.0), 1.0), message)

    _step(0.0, "Building terrain...")
    cache = cache and mc.enabled()
    dem_shape = z_mm.shape
    terrain = Terrain(np.asarray(z_mm, np.float64), bbox or {}, scale)
    if terrain_max_error_mm is None:
        terrain_max_error_mm = max(TERRAIN_MAX_ERROR_MM,
                                   0.5 * SOURCE_VERTICAL_STEP_M * scale.z_mm_per_m)
    t0 = time.perf_counter()
    styles = resolve_layers(layer_overrides)
    pad_stats = None
    if level_ground and bbox:
        pad_polys = _pad_polygons(terrain, layers_geojson, styles,
                                  {str(k) for k in (landmark_overrides or {})}, cache)
        layer_h = max((styles[n].layer_height_mm for n in PAD_LAYERS if n in styles), default=0.1)
        z_pad, pad_stats = level_pads(terrain, pad_polys, layer_h)
        logger.info("level_ground: %d footprints, %s", len(pad_polys), pad_stats)
        if pad_stats["pads"]:
            terrain = Terrain(z_pad, terrain.bbox, scale, unpadded=terrain.z, pad_min_mm=layer_h)
    ground = terrain_solid(terrain, terrain_max_error_mm, cache=cache)
    timings = {"terrain": round(time.perf_counter() - t0, 2)}
    ground_m = _manifold(ground)

    report: dict = {"scale": scale.describe(), "dem_shape": list(dem_shape),
                    "diagonal_km": round(bbox_diagonal_km(bbox), 2) if bbox else None,
                    "tolerances_mm": {"terrain": terrain_max_error_mm, "outline": SIMPLIFY_TOL_MM,
                                      "snap": SNAP_MM, "min_footprint_mm2": MIN_FOOTPRINT_MM2},
                    # full-resolution grid solid (top + bottom) vs the adaptive one
                    "terrain_faces": {"grid": 4 * (dem_shape[0] - 1) * (dem_shape[1] - 1),
                                      "adaptive": int(len(ground[1]))},
                    "layers": {}}
    if pad_stats is not None:
        report["level_ground"] = pad_stats

    terrain_digest = mc.digest(terrain.z) if cache else ""
    trail_stats = None
    tstyle = styles.get("trails")
    tfeats = (layers_geojson.get("trails") or {}).get("features") or []
    if tstyle is not None and tstyle.enabled and tfeats and bbox:
        ctx = {**(trail_context or {}), **layers_geojson}
        kept, trail_stats = filter_trails(
            tfeats, terrain, (ctx.get("buildings") or {}).get("features"),
            (ctx.get("roads") or {}).get("features"))
        layers_geojson = {**layers_geojson, "trails": {"type": "FeatureCollection", "features": kept}}
    adds: dict[str, mf.Manifold] = {}
    cuts: dict[str, mf.Manifold] = {}
    cut_layers: dict[str, tuple[list[dict], LayerStyle]] = {}
    layer_keys: dict[str, str] = {}
    plan = LandmarkPlan(landmark_overrides) if landmark_overrides else None
    building_feats = (layers_geojson.get("buildings") or {}).get("features") or []
    buildings_on = bool(building_feats) and getattr(styles.get("buildings"), "enabled", False)
    cover = None  # built on first use: indexing a city's footprints takes seconds
    # Steps for the progress callback: the layers to build, the canopy, assembly, simplify.
    n_layers = sum(1 for n in styles if styles[n].enabled and (layers_geojson.get(n) or {}).get("features"))
    n_steps = n_layers + (1 if canopy else 0) + 2
    done_steps = 0
    for name in LAYER_PRIORITY + [n for n in styles if n not in LAYER_PRIORITY]:
        style = styles.get(name)
        feats = (layers_geojson.get(name) or {}).get("features") or []
        if style is None or not style.enabled or not feats:
            continue
        if not bbox:
            raise ValueError(f"layer {name!r} needs the model's bbox to place its features")
        copies = 0
        if name in BUILDING_COPY_LAYERS and buildings_on:
            if cover is None:
                cover = building_cover(building_feats)
            feats, copies = drop_building_copies(feats, cover)
            if not feats:
                report["layers"][name] = {"mode": style.mode, "building_copies_dropped": copies}
                continue
        _step(0.05 + 0.85 * done_steps / n_steps, f"Building {name}...")
        done_steps += 1
        t0 = time.perf_counter()
        u, rep, layer_keys[name] = _layer_solid(name, feats, style, terrain, plan,
                                                terrain_digest, cache)
        rep["seconds"]["total"] = round(time.perf_counter() - t0, 2)
        report["layers"][name] = {"mode": style.mode, **rep}
        if copies:
            report["layers"][name]["building_copies_dropped"] = copies
        if name == "trails" and trail_stats:
            report["layers"][name].update(trail_stats)
        if u is not None:
            (cuts if style.mode in ("engraved", "water") else adds)[name] = u
        if style.mode in ("engraved", "water"):
            cut_layers[name] = (feats, style)
    tstyle = styles.get("trees")
    if canopy and tstyle is not None and tstyle.enabled and bbox:
        _step(0.05 + 0.85 * done_steps / n_steps, "Building trees...")
        done_steps += 1
        t0 = time.perf_counter()
        u, rep, layer_keys["trees"] = _canopy_solid(
            canopy, terrain, tstyle, terrain_digest, cache,
            _wall_keepout(layers_geojson, styles, terrain, cache))
        rep["seconds"] = {"total": round(time.perf_counter() - t0, 2)}
        report["layers"]["trees"] = {"mode": tstyle.mode, **rep}
        if u is not None and "trails" in cut_layers:
            u, layer_keys["trees"] = _clear_canopy_under(
                u, layer_keys["trees"], *cut_layers["trails"], terrain, cache)
        if u is not None:
            adds["trees"] = u
    elif canopy is not None and not canopy and getattr(canopy, "reason", ""):
        report["layers"]["trees"] = {"mode": "canopy", "off": canopy.reason}
    if plan is not None:
        report["landmarks"] = plan.report

    sources = {}
    for lname, (lfeats, lstyle) in cut_layers.items():
        group = "trails" if lname == "trails" else "water"
        sources.setdefault(group, []).append(
            lambda lname=lname, lfeats=lfeats, lstyle=lstyle:
                layer_polygons(lname, lfeats, lstyle, terrain, cache)[0])
    sources = {g: (lambda fs=fs: [p for f in fs for p in f()]) for g, fs in sources.items()}

    # The whole model: with every input unchanged, assembly and the lossless
    # simplification (most of a rebuild) are skipped too.
    model_key = (mc.digest(mc.MODEL_CACHE_VERSION, "model", terrain_digest, terrain_max_error_mm,
                           scale.mm_per_px, sorted(layer_keys.items()), bool(simplify), bool(level_ground))
                 if cache else "")
    got = _read_model(model_key) if cache else None
    if got is not None:
        merged, parts, cached_rep = got
        report.update(cached_rep)
        report["model_cached"] = True
        timings["assemble"] = 0.0
        report["seconds"] = timings
        return CityModel(merged, parts, scale, report, sources)

    _step(0.05 + 0.85 * done_steps / n_steps, "Assembling the model...")
    t0 = time.perf_counter()
    merged, parts = assemble_model(ground_m, adds, cuts)
    timings["assemble"] = round(time.perf_counter() - t0, 2)
    t0 = time.perf_counter()
    if simplify:
        _step(0.05 + 0.85 * (done_steps + 1) / n_steps, "Simplifying the model...")
        before = len(merged.faces)
        # The merged model and every part are simplified separately (shared surfaces
        # simplify differently on each side, so merged cannot be rebuilt from the
        # parts). They are independent and mostly GEOS / numpy work that releases the
        # GIL: 4 threads, largest first, took Granada from 22 s to 10 s.
        from concurrent.futures import ThreadPoolExecutor

        jobs = {"__merged__": merged, **parts}
        order = sorted(jobs, key=lambda k: -len(jobs[k].faces))
        with ThreadPoolExecutor(max_workers=4) as ex:
            done = dict(zip(order, ex.map(lambda k: lossless_simplify(jobs[k]), order), strict=True))
        merged = done.pop("__merged__")
        parts = {k: done[k] for k in parts}
        report["lossless_simplify"] = {"faces_before": before, "faces_after": len(merged.faces)}
        timings["simplify"] = round(time.perf_counter() - t0, 2)
    report["seconds"] = timings

    report["merged"] = {"faces": len(merged.faces), "watertight": welded_watertight(merged),
                        "volume_mm3": round(float(merged.volume), 1),
                        "size_mm": [round(float(x), 2) for x in merged.extents]}
    report["parts"] = {k: len(v.faces) for k, v in parts.items()}
    if cache:
        _write_model(model_key, merged, parts,
                     {k: report[k] for k in ("merged", "parts", "lossless_simplify") if k in report})
    return CityModel(merged, parts, scale, report, sources)


def assemble_model(ground_m: mf.Manifold, adds: dict[str, mf.Manifold],
                   cuts: dict[str, mf.Manifold]
                   ) -> tuple[trimesh.Trimesh, dict[str, trimesh.Trimesh]]:
    """The merged solid and the disjoint 3MF parts from the terrain and layer solids.

    ``adds`` (raised / extruded layers) in priority order: each part is its layer
    minus the terrain and every earlier layer, and minus every cut (engraved /
    water layers). The merged solid is the union of everything minus the cuts.
    """
    cut_all = mf.Manifold.batch_boolean(list(cuts.values()), mf.OpType.Add) if cuts else None
    ground_cut = ground_m - cut_all if cut_all is not None else ground_m

    parts: dict[str, trimesh.Trimesh] = {"terrain": _to_trimesh(ground_cut)}
    # Sequential on purpose (2026-09-29, Granada): one batch union of all layers
    # (5 s), per-part subtraction chains without the growing union (34 s), threads
    # (no gain: manifold3d holds the GIL) and batching small layers were all slower.
    claimed = ground_m
    for name, m in adds.items():
        own = m - claimed
        if cut_all is not None:
            own = own - cut_all
        if not own.is_empty():
            parts[name] = _to_trimesh(own)
        claimed = claimed + m
    merged = _to_trimesh(claimed - cut_all if cut_all is not None else claimed)
    return merged, parts


def _read_model(key: str) -> tuple[trimesh.Trimesh, dict, dict] | None:
    """(merged, parts, report fields) from the ``city_models`` cache, or None."""
    from geo2stl.cache import read_array_cache

    got = read_array_cache("city_models", key)
    if got is None:
        return None
    arrays, meta = got
    try:
        mesh = {n: trimesh.Trimesh(arrays[f"{i}_v"].astype(np.float64),
                                   arrays[f"{i}_f"].astype(np.int64), process=False)
                for i, n in enumerate(meta["names"])}
    except KeyError:
        return None
    merged = mesh.pop("__merged__")
    return merged, mesh, meta["report"]


def _write_model(key: str, merged: trimesh.Trimesh, parts: dict, rep: dict) -> None:
    from geo2stl.cache import write_array_cache

    names = ["__merged__", *parts]
    meshes = [merged, *parts.values()]
    arrays = {}
    for i, m in enumerate(meshes):
        arrays[f"{i}_v"] = np.asarray(m.vertices, np.float64)
        f = np.asarray(m.faces)
        arrays[f"{i}_f"] = f.astype(np.int32 if len(m.vertices) < 2**31 else np.int64)
    write_array_cache("city_models", key, arrays, {"names": names, "report": rep}, keep_dtype=True)
