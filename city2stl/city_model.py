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

from city2stl.citymodel.build import (  # noqa: F401
    TREE_CLEAR_LAYERS,
    _polygons_key,
    build_layer,
    depth_classes,
    layer_polygons,
    layer_preflight,
    union_polygons,
    viewer_parts,
)
from city2stl.citymodel.geometry import (  # noqa: F401
    _depinch,
    _line_width_m,
    _roof,
    _roofed,
    _slab,
    assemble_parts,
    feature_polygons,
    is_open_enclosure,
    is_part,
    merge_flat_roofs,
    split_on_ground,
    triangulate_polygon,
    widen_thin,
)
from city2stl.citymodel.layers import (  # noqa: F401
    DEFAULT_LAYERS,
    LAYER_PRIORITY,
    PISTE_LINE_WIDTH_M,
    RING_LAYERS,
    WALL_PIECE_MM,
    LayerStyle,
    filter_trail_kinds,
    is_downhill_piste,
    resolve_layers,
    trail_kind,
)
from city2stl.citymodel.meshops import (  # noqa: F401
    CONTACT_SPLIT_MM,
    _manifold,
    _to_trimesh,
    lossless_simplify,
    welded_watertight,
)
from city2stl.citymodel.on_terrain import (  # noqa: F401
    BUILDING_COPY_LAYERS,
    CityModel,
    assemble_model,
    build_city_model,
    build_on_terrain,
    building_cover,
    drop_building_copies,
    level_pads,
)
from city2stl.citymodel.scale import (  # noqa: F401
    AUTO_TRUE_SCALE_MAX_KM,
    ENCLOSURE_TWIN_DIFF,
    MAX_SLENDERNESS,
    MIN_FOOTPRINT_MM2,
    MIN_LEFTOVER_WIDTH_MM,
    OPEN_ENCLOSURE_MAX_INNER_SHARE,
    OPEN_ENCLOSURE_MIN_INNER,
    PAD_LAYERS,
    PAD_MAX_DROP_MM,
    PRINT_MIN_WIDTH_MM,
    ROUND_QUAD_SEGS,
    SIMPLIFY_TOL_MM,
    SNAP_MM,
    SOURCE_VERTICAL_STEP_M,
    TERRAIN_MAX_ERROR_MM,
    TILED_UNION_MIN,
    TILED_UNION_TILE_MM,
    Mesh,
    Mode,
    ModelScale,
    choose_scale,
)
from city2stl.citymodel.terrain import (  # noqa: F401
    Terrain,
    prepare_dem,
    terrain_solid,
    terrain_tin,
    terrain_tolerance,
)
from city2stl.citymodel.trails import (  # noqa: F401
    TRAIL_BUILT_UP_M,
    TRAIL_MAX_SHARE,
    TRAIL_ROAD_M,
    TRAIL_SAMPLE_M,
    filter_trails,
)
