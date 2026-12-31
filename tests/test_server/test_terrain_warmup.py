"""F-PREVIEWREUSE step 4: a plain preview warms the terrain solid so the export hits the cache."""
import json
import logging
import threading
import time

import pytest

from app.server.core.export import terrain_warmup

H = W = 40
BODY = {"dem_values": [float((i * 7) % 23) for i in range(H * W)], "height": H, "width": W,
        "model_height": 10.0, "base_height": 2.0, "exaggeration": 1.0, "name": "t",
        "bbox": {"north": 40.05, "south": 40.0, "east": -104.95, "west": -105.0}}


@pytest.fixture()
def warm(monkeypatch):
    monkeypatch.setattr(terrain_warmup, "ENABLED", True)
    yield
    terrain_warmup.cancel()
    terrain_warmup.wait_idle()


def _solid_lines(caplog):
    out = []
    for rec in caplog.records:
        msg = rec.getMessage()
        if rec.name == "perf" and msg.startswith("perf "):
            d = json.loads(msg[5:])
            if d["step"] == "terrain_solid":
                out.append(d)
    return out


def test_disabled_under_pytest_by_default():
    assert terrain_warmup.enabled() is False
    assert terrain_warmup.submit(lambda: None) is False


def test_preview_then_export_hits_terrain_cache(client, warm, caplog):
    with caplog.at_level(logging.INFO, logger="perf"):
        assert client.post("/api/export/preview", json=BODY).status_code == 200
        assert terrain_warmup.wait_idle()
        warmed = _solid_lines(caplog)
        assert warmed and warmed[-1].get("cache") != "hit"
        caplog.clear()
        tid = client.post("/api/export/start", json={**BODY, "format": "stl"}).json()["task_id"]
        deadline = time.monotonic() + 60
        while client.get(f"/api/export/status/{tid}").json()["status"] == "running":
            assert time.monotonic() < deadline
            time.sleep(0.05)
    lines = _solid_lines(caplog)
    assert lines and lines[-1]["cache"] == "hit"


def test_newest_request_wins_and_pending_is_dropped(warm):
    gate = threading.Event()
    ran = []
    terrain_warmup.submit(lambda: (gate.wait(5), ran.append("running")))
    time.sleep(0.1)                       # the worker has taken the first job
    terrain_warmup.submit(lambda: ran.append("old"))
    terrain_warmup.submit(lambda: ran.append("new"))
    gate.set()
    assert terrain_warmup.wait_idle()
    assert ran == ["running", "new"]


def test_export_start_cancels_pending_warmup(client, warm):
    gate = threading.Event()
    ran = []
    terrain_warmup.submit(lambda: gate.wait(5))
    time.sleep(0.1)
    terrain_warmup.submit(lambda: ran.append("pending"))
    tid = client.post("/api/export/start", json={**BODY, "format": "stl"}).json()["task_id"]
    gate.set()
    assert terrain_warmup.wait_idle()
    assert ran == []
    assert tid


def test_export_mid_warmup_joins_it_and_meshes_once(client, warm, monkeypatch):
    """An export started while the warm-up builds the same solid waits for it."""
    import numpy as np

    import city2stl.citymodel.terrain as terrain_mod
    real = terrain_mod.tin_solid
    calls = []
    started = threading.Event()
    gate = threading.Event()

    def slow(*a, **k):
        calls.append(threading.current_thread().name)
        started.set()
        gate.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(terrain_mod, "tin_solid", slow)
    assert client.post("/api/export/preview", json=BODY).status_code == 200
    assert started.wait(10)                   # warm-up is inside tin_solid
    tid = client.post("/api/export/start", json={**BODY, "format": "stl"}).json()["task_id"]
    time.sleep(0.5)                           # the export has reached terrain_solid and waits
    gate.set()
    deadline = time.monotonic() + 60
    while client.get(f"/api/export/status/{tid}").json()["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert client.get(f"/api/export/status/{tid}").json()["status"] == "complete"
    assert calls == ["terrain-warmup"]
    assert len(client.get(f"/api/export/download/{tid}").content) > 0
    assert np is not None
