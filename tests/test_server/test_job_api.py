"""F-APICONTRACT 10a: one job API. Every job start answers 202 with ``Location: /api/jobs/{task_id}``,
the Location answers a job status, ``DELETE`` cancels, and the per-area routes stay as deprecated aliases."""

from __future__ import annotations

import time

from test_benchmark_router import bench  # noqa: F401  (fixture)
from test_registration_panel import pack_dir, write_pack  # noqa: F401  (fixture)

from app.api_models.jobs import JobStatus
from app.server.core import jobs


def _wait(client, location, timeout=15):
    end = time.time() + timeout
    body = {}
    while time.time() < end:
        body = client.get(location).json()
        if body["status"] != "running":
            return body
        time.sleep(0.05)
    return body


def _check_start(client, r):
    assert r.status_code == 202, r.text
    loc = r.headers["location"]
    assert loc == f"/api/jobs/{r.json()['task_id']}"
    got = client.get(loc)
    assert got.status_code == 200
    JobStatus.model_validate(got.json())
    return loc


def test_benchmark_start_is_202_with_location(client, bench, monkeypatch):  # noqa: F811
    from app.server.core.city import benchmark_scores as bs
    monkeypatch.setattr(bs, "score_region", lambda *a, **k: {"ok": True})
    loc = _check_start(client, client.post("/api/benchmark/score", json={"region": "miami"}))
    assert _wait(client, loc)["status"] == "done"


def test_plate_registration_start_is_202_with_location(client, pack_dir, monkeypatch):  # noqa: F811
    # A real placement fetches terrain in a thread that can outlive the test.
    from app.server.core.registration import plate_registration
    monkeypatch.setattr(plate_registration, "run_plate_registration", lambda slug, **kw: {"slug": slug})
    write_pack(pack_dir)
    loc = _check_start(client, client.post("/api/registration/plate/start", json={"slug": "testcity_spain"}))
    assert client.delete(loc).status_code == 204


def test_export_and_city_starts_are_202(client, monkeypatch):
    # The city job outlives the test (cancel is cooperative): it must not reach Overpass.
    monkeypatch.setattr("app.server.core.city.city_data.fetch_osm_data", lambda *a, **k: {})
    r = client.post("/api/export/start", json={"format": "stl", "dem_values_b64": "", "dimensions": [2, 2]})
    assert r.status_code in (202, 400)
    if r.status_code == 202:
        _check_start(client, r)
    small = {"north": 46.01, "south": 46.0, "east": 7.01, "west": 7.0, "layers": ["buildings"]}
    started = client.post("/api/cities/start", json=small)
    assert started.status_code == 202
    assert started.headers["location"] == f"/api/jobs/{started.json()['task_id']}"
    client.delete(started.headers["location"])


def test_delete_cancels_and_post_cancel_is_the_deprecated_alias(client):
    registry = jobs.JobRegistry("test-kind", ttl=60)
    import threading
    gate = threading.Event()
    job = registry.start(lambda tid: jobs.Job(task_id=tid), lambda j: gate.wait(5))
    try:
        assert client.delete(f"/api/jobs/{job.task_id}").status_code == 204
        assert job.cancel_event.is_set()
        assert client.post(f"/api/jobs/{job.task_id}/cancel").status_code == 200
    finally:
        gate.set()
    assert client.delete("/api/jobs/nope").status_code == 404


def test_schema_marks_the_aliases_deprecated_and_documents_202(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path, method in [("/api/cities/status/{task_id}", "get"), ("/api/cities/cancel/{task_id}", "post"),
                         ("/api/export/status/{task_id}", "get"), ("/api/jobs/{task_id}/cancel", "post"),
                         ("/api/registration/plate/status/{task_id}", "get"),
                         ("/api/skyline/runs/{task_id}", "get"), ("/api/plate/jobs/{task_id}", "get"),
                         ("/api/regions/detect-ski/status/{task_id}", "get")]:
        assert paths[path][method].get("deprecated") is True, path
    for path in ("/api/export/start", "/api/cities/start", "/api/skyline/runs", "/api/benchmark/score",
                 "/api/registration/plate/start", "/api/plate/plates/{slug}/refine",
                 "/api/photo/regions/{region}/register"):
        assert "202" in paths[path]["post"]["responses"], path
    assert "204" in paths["/api/jobs/{task_id}"]["delete"]["responses"]
    assert not paths["/api/jobs/{task_id}"]["get"].get("deprecated")
