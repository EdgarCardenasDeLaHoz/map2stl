"""GET /api/jobs/{id}/events: server-sent job status (routers/jobs.py)."""

from __future__ import annotations

import json
import threading

import pytest

from app.server.core import jobs
from app.server.routers import jobs as jobs_router


@pytest.fixture
def reg():
    r = jobs.JobRegistry("test-sse", ttl=60)
    yield r
    jobs._registries.remove(r)


def _events(resp):
    """Parse a streamed body into (event, data) pairs; keepalives are ('keepalive', None)."""
    out = []
    for block in resp.text.split("\n\n"):
        if block.startswith(": keepalive"):
            out.append(("keepalive", None))
        elif block.startswith("event:"):
            ev, data = block.split("\n", 1)
            out.append((ev[len("event: "):], json.loads(data[len("data: "):])))
    return out


def test_unknown_id_is_404(client):
    assert client.get("/api/jobs/nope/events").status_code == 404


def test_finished_job_yields_one_event_then_closes(client, reg):
    job = reg.add(jobs.Job(task_id="fin"))
    job.finish("done", "ok")
    with client.stream("GET", "/api/jobs/fin/events") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["x-accel-buffering"] == "no"
        r.read()
    ev = _events(r)
    assert len(ev) == 1 and ev[0][0] == "status"
    assert ev[0][1]["status"] == "done" and ev[0][1]["task_id"] == "fin"


def test_updates_stream_then_close_on_completion(client, reg):
    job = reg.add(jobs.Job(task_id="live"))
    seen = threading.Event()
    real = jobs_router.status_body

    def spy(kind, j):
        body = real(kind, j)
        seen.set()
        return body
    jobs_router.status_body = spy
    try:
        def worker():
            for i, pct in enumerate((30, 60), 1):
                seen.wait(5)
                seen.clear()
                job.update(pct, f"step {i}")
            seen.wait(5)
            job.finish("done", "end")
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        with client.stream("GET", "/api/jobs/live/events") as r:
            r.read()
        t.join(5)
    finally:
        jobs_router.status_body = real
    ev = [e for e in _events(r) if e[0] == "status"]
    assert [e[1]["status"] for e in ev] == ["running", "running", "running", "done"]
    assert [e[1]["progress"] for e in ev][:3] == [0, 30, 60]


def test_keepalive_when_idle(client, reg, monkeypatch):
    monkeypatch.setattr(jobs_router, "KEEPALIVE_S", 0.05)
    job = reg.add(jobs.Job(task_id="idle"))
    threading.Timer(0.4, job.finish, args=("done", "x")).start()
    with client.stream("GET", "/api/jobs/idle/events") as r:
        r.read()
    ev = _events(r)
    assert ("keepalive", None) in ev
    assert ev[-1][1]["status"] == "done"


def test_kind_body_matches_its_status_route(client, reg):
    from app.server.routers import skyline
    job = reg.add(jobs.Job(task_id="k"))
    job.finish("done")
    assert jobs_router.status_body("test-sse", job) == job.snapshot()
    assert "result" in skyline.status_body(job)
