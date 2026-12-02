"""Final height grid for the Edit tab's "Final height" layer (F-FINALHEIGHT).

Runs the export's raster terrain stage (water subtraction, river carve, sea cap) and,
when ``layers.trees.enabled``, adds the lidar canopy, so the Edit tab can draw the height
grid the printed terrain is built from. Buildings, roads and other vector solids are not
rasterised. A canopy failure never fails the request: it adds a note.
"""
from __future__ import annotations

import base64
import logging

import numpy as np

from app.server.core.city_data import get_city_layers
from app.server.core.city_model_task import city_osm_params, normalize_request, wants_trees
from app.server.core.export import terrain_stage
from app.server.core.export_params import ExportContext
from city2stl.canopy import canopy_layer

logger = logging.getLogger(__name__)


def _canopy_mm(layer, bbox: dict, shape: tuple[int, int], z_mm_per_m: float) -> np.ndarray:
    """Canopy height in mm resampled (nearest) onto the terrain grid; 0 outside the crowns."""
    h, w = shape
    lon = bbox["west"] + (np.arange(w) + 0.5) / w * (bbox["east"] - bbox["west"])
    lat = bbox["north"] - (np.arange(h) + 0.5) / h * (bbox["north"] - bbox["south"])
    inv = ~layer.transform
    cols = np.floor(inv.a * lon[None, :] + inv.b * lat[:, None] + inv.c).astype(int)
    rows = np.floor(inv.d * lon[None, :] + inv.e * lat[:, None] + inv.f).astype(int)
    ch, cw = layer.height_m.shape
    ok = (cols >= 0) & (cols < cw) & (rows >= 0) & (rows < ch)
    out = np.zeros(shape, dtype=np.float64)
    out[ok] = np.nan_to_num(layer.height_m[rows[ok], cols[ok]].astype(np.float64), nan=0.0)
    return out * z_mm_per_m


def terrain_height(data: dict) -> dict:
    """The final terrain height grid (float32 mm, row 0 north) for a city export body.

    Returns ``values_b64``, ``rows``, ``cols``, ``min_mm``, ``max_mm`` and ``notes``.
    Raises ``ValueError`` for a request without a DEM.
    """
    data = normalize_request(data)
    p = ExportContext.from_request(data)
    if not p.dem_values or not p.height or not p.width:
        raise ValueError("Missing DEM data")
    field = terrain_stage(p, data)
    z = np.asarray(field.z_mm, dtype=np.float64)
    notes: list[str] = []
    if wants_trees(data):
        if not p.bbox:
            notes.append("Trees skipped: the request has no bbox")
        else:
            try:
                tol, min_area = city_osm_params(data)
                osm = get_city_layers(p.bbox["north"], p.bbox["south"], p.bbox["east"],
                                      p.bbox["west"], ["buildings", "green"], tol, min_area)
                layer = canopy_layer(p.bbox, osm.get("buildings"), osm.get("green"), field.scale,
                                     preview=bool(data["layers"]["trees"].get("preview")))
                if layer:
                    z = z + _canopy_mm(layer, p.bbox, z.shape, field.scale.z_mm_per_m)
                else:
                    notes.append(f"No canopy: {layer.reason or 'nothing found'}")
            except Exception as exc:   # lidar / OSM outage: terrain only
                logger.warning("Final height: canopy skipped: %s", exc)
                notes.append(f"Canopy skipped: {exc}")
    z32 = np.ascontiguousarray(z, dtype=np.float32)
    return {
        "values_b64": base64.b64encode(z32.tobytes()).decode("ascii"),
        "rows": int(z32.shape[0]), "cols": int(z32.shape[1]),
        "min_mm": float(z32.min()), "max_mm": float(z32.max()),
        "notes": notes,
    }
