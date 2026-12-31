"""Payloads of ``/api/print/*``, ``/api/benchmark/*`` and ``/api/skyline/*`` fit their models
(F-APICONTRACT 9e). Fixtures come from the existing router tests; no Cura, network or GPU."""

from __future__ import annotations

import json
import time

import pytest
from test_benchmark_router import bench  # noqa: F401  (fixture)
from test_print_slice import FAKE_PATHS, SYNTH_GCODE, client, task  # noqa: F401  (fixtures)

from app.api_models import benchmark as bm
from app.api_models import print as pm
from app.api_models import skyline as sm
from app.server.core.city import skyline_runs as sr
from app.server.core.export import slicer
from app.server.routers import print as print_router
from app.server.routers import reports as reports_router
from geo2stl import google_usage as gu


def test_print_payloads(client, task, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(slicer, "cura_paths", lambda: FAKE_PATHS)
    stats = {"print_time_s": 635, "filament_mm": 668.7, "filament_g": 1.99, "layer_count": 49, "seconds": 0.1}

    def fake_slice(mesh, out, progress=None, cancel=None, **_):
        open(out, "wb").write(SYNTH_GCODE.encode())
        return stats

    monkeypatch.setattr(slicer, "slice_mesh", fake_slice)
    prof = client.get("/api/print/profiles").json()
    assert not pm.PrintProfiles.model_validate(prof).model_extra
    started = client.post("/api/print/slice", json={"task_id": "print-test", "piece": "r0c0"}).json()
    assert not pm.PrintSliceStarted.model_validate(started).model_extra
    for _ in range(100):
        st = client.get(f"/api/print/status/{started['job_id']}").json()
        if st["done"]:
            break
        time.sleep(0.05)
    parsed = pm.PrintStatus.model_validate(st)
    assert not parsed.model_extra and parsed.stats.layer_count == 49
    monkeypatch.setattr(print_router, "CURA_EXPORT_DIR", tmp_path / "cura")
    monkeypatch.setattr(slicer.subprocess, "Popen", lambda *a, **k: None)
    opened = client.post("/api/print/open-in-cura", json={"task_id": "print-test", "piece": "r0c0"}).json()
    assert not pm.CuraOpened.model_validate(opened).model_extra


def test_benchmark_payloads(client, bench, monkeypatch):  # noqa: F811
    regions = client.get("/api/benchmark/regions").json()
    parsed = bm.BenchmarkRegions.model_validate(regions)
    assert not parsed.model_extra and not parsed.regions[0].model_extra
    detail = client.get("/api/benchmark/regions/miami").json()
    assert not bm.BenchmarkRegionDetail.model_validate(detail).model_extra
    gap = client.get("/api/benchmark/regions/miami/gap").json()
    assert not bm.BenchmarkGapResponse.model_validate(gap).model_extra
    assert not bm.BenchmarkUsage.model_validate(client.get("/api/benchmark/usage").json()).model_extra
    job = client.post("/api/benchmark/score", json={"region": "miami"}).json()
    assert not bm.BenchmarkScoreJob.model_validate(job).model_extra


def _building(i, tier):
    x = -75.5 + i * 0.001
    return {"feature_id": f"w{i}", "name": f"B{i}", "effective_height_m": 30.0,
            "effective_height_source": "street_view", "tier": tier, "n_seeds": 2, "height_tag_m": None,
            "footprint_lonlat": [[x, 10.4], [x + 0.0005, 10.4], [x + 0.0005, 10.4005], [x, 10.4]]}


@pytest.fixture
def skyline_root(tmp_path, monkeypatch):
    root = tmp_path / "region_reports"
    d = root / "Cartagena_v20_agree"
    d.mkdir(parents=True)
    (d / "heights.json").write_text(json.dumps({"region": "Cartagena", "buildings": [_building(0, "prior")]}))
    (d / "index.html").write_text("<html></html>")
    monkeypatch.setitem(reports_router._ROOTS, "region", root)
    return root


def test_skyline_payloads(client, skyline_root, monkeypatch):  # noqa: F811
    reports = client.get("/api/skyline/regions/Cartagena/reports").json()
    parsed = sm.SkylineReports.model_validate(reports)
    assert not parsed.model_extra and not parsed.reports[0].model_extra
    assert not sm.SkylineMap.model_validate(client.get("/api/skyline/reports/Cartagena_v20_agree/map").json()).model_extra
    from skyline import streetview_io as sv
    monkeypatch.setattr(sr, "seed_points", lambda region: [{"lat": 1, "lon": 2, "pitch": 0.0, "fov": 80.0, "pano_id": "a"}])
    monkeypatch.setattr(sv, "image_is_cached", lambda p: False)
    gu.record("streetview_image", 5)
    est = client.get("/api/skyline/estimate", params={"region": "Cartagena"}).json()
    assert not sm.SkylineEstimate.model_validate(est).model_extra


def test_skyline_run_snapshot_fits_the_model():
    job = sr.RunJob(task_id="t", params={}, report="r")
    body = {**job.snapshot(), "result": None}
    assert not sm.SkylineRun.model_validate(body).model_extra


def test_schema_declares_the_errors(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {"404", "501"} <= set(paths["/api/print/slice"]["post"]["responses"])
    assert "404" in paths["/api/benchmark/regions/{region}"]["get"]["responses"]
    assert "409" in paths["/api/skyline/runs"]["post"]["responses"]
