"""The export pipeline logs a ``perf`` line for the terrain stage, preview mesh and terrain solid.

F-PREVIEWREUSE step 1: the timing script (scripts/perf/export_reuse_timing.py) reads these
step names, so renaming one must fail here.
"""
import json
import logging

import numpy as np

from city2stl.citymodel.scale import ModelScale
from city2stl.citymodel.terrain import Terrain, terrain_solid


def _steps(caplog) -> dict[str, dict]:
    out = {}
    for rec in caplog.records:
        msg = rec.getMessage()
        if rec.name == "perf" and msg.startswith("perf "):
            d = json.loads(msg[5:])
            out[d["step"]] = d
    return out


def test_preview_logs_terrain_stage_and_preview_mesh(client, caplog):
    h = w = 24
    body = {"dem_values": [float(i % 17) for i in range(h * w)], "height": h, "width": w,
            "model_height": 10.0, "base_height": 2.0, "exaggeration": 1.0, "name": "t"}
    with caplog.at_level(logging.INFO, logger="perf"):
        r = client.post("/api/export/preview", json=body)
    assert r.status_code == 200, r.text
    steps = _steps(caplog)
    assert {"terrain_stage", "preview_mesh"} <= steps.keys()
    assert steps["terrain_stage"]["s"] >= 0
    assert steps["preview_mesh"]["key"]["solid"] is True


def test_terrain_solid_logs_step_and_tags_cache_hit(tmp_data_dir, caplog):
    z = np.add.outer(np.arange(16.0), np.arange(16.0)).astype(np.float32)
    scale = ModelScale(mm_per_px=1.0, m_per_px=10.0, z_mode="fit", z_mm_per_m=0.1,
                       exaggeration=1.0, elev_min_m=0.0, base_mm=2.0)
    bbox = {"north": 40.0, "south": 39.9, "east": -75.1, "west": -75.2}
    with caplog.at_level(logging.INFO, logger="perf"):
        terrain_solid(Terrain(z, bbox, scale), cache=True)
        first = _steps(caplog)["terrain_solid"]
        caplog.clear()
        terrain_solid(Terrain(z, bbox, scale), cache=True)
        second = _steps(caplog)["terrain_solid"]
    assert first.get("cache") != "hit"
    assert second["cache"] == "hit"
