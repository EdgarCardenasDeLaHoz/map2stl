"""Compatibility shim: the photo-label camera fit on the terrain now lives in the package.

- `solve_terrain`, `label_priors`, `is_named` and the fit constants:
  `skyline.camera_solver` (beside the column-only `solve_pose` that seeds it).
- `project_buildings`, `building_height` and the visibility-raster constants:
  `skyline.photo_view` (beside `PinholeCamera`).

Moved in F-UNIFY Phase 3 (the cylindrical-strip camera, off-DEM labels and measured heights
of the photopano branch were ported there in the merge) so the app and the tool share one camera-solve API;
this module only keeps `import terrain_solve as ts` working for the tool and its tests.
"""
from __future__ import annotations

from skyline import photo_view as pv  # noqa: F401
from skyline.camera_solver import (  # noqa: F401
    MAX_H,
    MIN_LABELS,
    PRIOR_SIGMA_M,
    PRIOR_WEIGHT,
    ROLL_GAIN,
    ROLL_MIN_LABELS,
    camera_from_params,
    is_named,
    label_priors,
    solve_terrain,
)
from skyline.camera_solver import solve_terrain_once as _solve  # noqa: F401
from skyline.photo_view import (  # noqa: F401
    CLAMP_PX,
    DEFAULT_BUILDING_H,
    LEVEL_H,
    M_PER_DEG_LAT,
    MAX_VISIBLE,
    MIN_DIST_M,
    MIN_VISIBLE_PX,
    NEAR_M,
    NUM_RE,
    PROJECT_RADIUS_M,
    building_height,
    clip_near,
    cyl_polys,
    drawn_height,
    parse_num,
    prism_faces,
    project_buildings,
    wrap_deg,
)
