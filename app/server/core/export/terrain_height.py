"""Final height grid for the Edit tab's "Final height" layer (F-FINALHEIGHT).

Runs the export's raster terrain stage (water subtraction, river carve, sea cap) and,
when ``layers.trees.enabled``, adds the lidar canopy, so the Edit tab can draw the height
grid the printed terrain is built from. Buildings, roads and other vector solids are not
rasterised. A canopy failure never fails the request: it adds a note.

Results are cached on disk under ``CACHE_ROOT/terrain_height/<sha256>.json.gz``, keyed by the
normalized request body (DEM values included) and ``CACHE_VERSION``; bump the version when the
terrain stage or canopy maths change. A result whose canopy was skipped by an error or outage
is not stored (transient). The folder keeps the newest ``MAX_CACHE_ENTRIES`` files.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging

import numpy as np

import geo2stl.cache as _gc
from app.server.core.city.city_data import CityAreaTooLarge, get_city_layers
from app.server.core.export.city_model_task import city_osm_params, normalize_request, wants_trees
from app.server.core.export.export import terrain_stage
from app.server.core.export.export_params import ExportContext
from city2stl.canopy import canopy_layer

logger = logging.getLogger(__name__)

CACHE_VERSION = 3   # 3: canopy crowns are domes split per tree (CANOPY_VERSION 3)
MAX_CACHE_ENTRIES = 60
_CACHE_NS = "terrain_height"


def _cache_dir():
    return _gc.CACHE_ROOT / _CACHE_NS


def cache_key(data: dict, dem_values=None) -> str:
    """sha256 of the normalized request body plus ``CACHE_VERSION``.

    ``dem_id`` is left out: the DEM store hands out a random id on every load, so keying on it
    missed after each reload. The DEM itself is keyed by its values (``dem_values``) instead.
    """
    body = {k: v for k, v in data.items() if k != "dem_id"}
    h = hashlib.sha256(f"v{CACHE_VERSION}:".encode())
    h.update(json.dumps(body, sort_keys=True, default=str).encode("utf-8"))
    if dem_values is not None:
        arr = np.ascontiguousarray(dem_values, dtype=np.float32)
        h.update(repr(arr.shape).encode("ascii"))
        h.update(arr.tobytes())
    return h.hexdigest()


def _cache_read(key: str) -> dict | None:
    path = _cache_dir() / f"{key}.json.gz"
    try:
        with gzip.open(path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:   # truncated or stale file: recompute  # noqa: BLE001 reason: a truncated or stale cache file is recomputed; logged
        logger.warning("Final height cache unreadable (%s): %s", path.name, exc)
        return None


def _cache_write(key: str, result: dict) -> None:
    d = _cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        blob = gzip.compress(json.dumps(result).encode("utf-8"), compresslevel=3)
        _gc.atomic_write(d / f"{key}.json.gz", lambda f: f.write(blob))
        files = sorted(d.glob("*.json.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[MAX_CACHE_ENTRIES:]:
            old.unlink(missing_ok=True)
    except Exception as exc:   # a full disk must not fail the request  # noqa: BLE001 reason: best-effort cache write; the result is already computed and returned
        logger.warning("Final height cache write failed: %s", exc)


def _canopy_mm(layer, bbox: dict, shape: tuple[int, int], z_mm_per_m: float) -> np.ndarray:
    """Canopy height in mm resampled (bilinear) onto the terrain grid; 0 outside the crowns.

    Bilinear, not nearest: the crowns are domes, and nearest sampling onto a grid that is not
    a whole multiple of the canopy's turned them back into stepped columns.
    """
    from scipy.ndimage import map_coordinates

    h, w = shape
    lon = bbox["west"] + (np.arange(w) + 0.5) / w * (bbox["east"] - bbox["west"])
    lat = bbox["north"] - (np.arange(h) + 0.5) / h * (bbox["north"] - bbox["south"])
    inv = ~layer.transform
    cols = inv.a * lon[None, :] + inv.b * lat[:, None] + inv.c - 0.5
    rows = inv.d * lon[None, :] + inv.e * lat[:, None] + inv.f - 0.5
    src = np.nan_to_num(layer.height_m.astype(np.float64), nan=0.0)
    out = map_coordinates(src, [rows, cols], order=1, mode="nearest")
    return np.maximum(out, 0.0) * z_mm_per_m


def terrain_height(data: dict) -> dict:
    """The final terrain height grid (float32 mm, row 0 north) for a city export body.

    Returns ``values_b64``, ``rows``, ``cols``, ``min_mm``, ``max_mm``, ``notes`` and
    ``cached`` (True when read from the disk cache). Raises ``ValueError`` for a request
    without a DEM.
    """
    data = normalize_request(data)
    p = ExportContext.from_request(data)
    if not p.dem_values or not p.height or not p.width:
        raise ValueError("Missing DEM data")
    key = cache_key(data, p.dem_values)
    hit = _cache_read(key)
    if hit is not None:
        return {**hit, "cached": True}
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
            except CityAreaTooLarge:   # deterministic, so the result is still cached
                notes.append("Trees left out: the region is too large for city data")
            except Exception as exc:   # lidar / OSM outage: terrain only  # noqa: BLE001 reason: optional layer; the skip and its cause are reported in the result notes
                logger.warning("Final height: canopy skipped: %s", exc)
                notes.append(f"Canopy skipped: {exc}")
    z32 = np.ascontiguousarray(z, dtype=np.float32)
    result = {
        "values_b64": base64.b64encode(z32.tobytes()).decode("ascii"),
        "rows": int(z32.shape[0]), "cols": int(z32.shape[1]),
        "min_mm": float(z32.min()), "max_mm": float(z32.max()),
        "notes": notes,
    }
    if not any(n.startswith("Canopy skipped") for n in notes):
        _cache_write(key, result)
    return {**result, "cached": False}
