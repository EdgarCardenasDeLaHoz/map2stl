"""Region tags (tags / tags_auto / tags_removed) and ski-area detection; no network."""

import sqlite3
import time

import pytest

from app.server.core.storage import region_tags as rt


def _box(name, half=0.05, **extra):
    return {"name": name, "north": 46 + half, "south": 46 - half,
            "east": 8 + half, "west": 8 - half, **extra}


@pytest.fixture()
def no_net(monkeypatch):
    calls = []
    monkeypatch.setattr(rt, "_cached_has_ski", lambda row: False)

    def fake(row):
        calls.append(row["name"])
        return counts.get(row["name"], 0)
    counts = {}
    monkeypatch.setattr(rt, "_count_pistes", fake)
    fake.counts, fake.calls = counts, calls
    return fake


def _run(client):
    tid = client.post("/api/regions/detect-ski").json()["task_id"]
    for _ in range(100):
        st = client.get(f"/api/regions/detect-ski/status/{tid}").json()
        if st["status"] != "running":
            return st
        time.sleep(0.05)
    raise AssertionError("detection did not finish")


def _tags(client, name):
    return next(r for r in client.get("/api/regions").json()["regions"] if r["name"] == name)


def test_migration_adds_columns_keeps_rows(tmp_path):
    from app.server.core.storage import db
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE regions (name TEXT PRIMARY KEY, label TEXT, description TEXT, "
              "north REAL NOT NULL, south REAL NOT NULL, east REAL NOT NULL, west REAL NOT NULL, "
              "dim INTEGER, depth_scale REAL, water_scale REAL, height REAL, base REAL, "
              "subtract_water INTEGER, sat_scale INTEGER)")
    c.execute("INSERT INTO regions (name,north,south,east,west) VALUES ('Old',1,0,1,0)")
    c.commit()
    c.close()
    db.init_db(p)
    db.init_db(p)  # idempotent
    with db.get_db(p) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(regions)")}
        row = conn.execute("SELECT name, tags FROM regions").fetchone()
    assert {"tags", "tags_auto", "tags_removed"} <= cols
    assert row["name"] == "Old" and row["tags"] == "[]"


def test_get_has_tag_fields(client):
    r = _tags(client, "TestRegion")
    assert r["tags"] == [] and r["tags_auto"] == [] and r["tags_removed"] == []


def test_put_normalises_and_clips_auto(client):
    body = {"name": "TestRegion", "north": 40.0, "south": 39.9, "east": -75.1, "west": -75.2,
            "tags": [" Ski ", "ski", "", "Lake"], "tags_auto": ["SKI", "gone"],
            "tags_removed": ["Hike", "hike"]}
    resp = client.put("/api/regions/TestRegion", json=body)
    assert resp.status_code == 200
    r = _tags(client, "TestRegion")
    assert r["tags"] == ["ski", "lake"]
    assert r["tags_auto"] == ["ski"]
    assert set(r["tags_auto"]) <= set(r["tags"])
    assert r["tags_removed"] == ["hike"]
    # None leaves them unchanged
    body2 = {k: v for k, v in body.items() if not k.startswith("tags")}
    client.put("/api/regions/TestRegion", json=body2)
    assert _tags(client, "TestRegion")["tags"] == ["ski", "lake"]


def test_post_accepts_tags(client):
    assert client.post("/api/regions", json=_box("P", tags=["Ski"])).status_code == 201
    assert _tags(client, "P")["tags"] == ["ski"]


def test_detection(client, no_net, monkeypatch):
    client.post("/api/regions", json=_box("Resort"))
    client.post("/api/regions", json=_box("Meadow"))
    client.post("/api/regions", json=_box("Huge", half=1.0))
    client.post("/api/regions", json=_box("Removed", tags_removed=["ski"]))
    client.post("/api/regions", json=_box("Boom"))
    client.post("/api/regions", json=_box("Zed"))
    no_net.counts.update({"Resort": 5, "Meadow": 2, "Huge": 9, "Removed": 9, "Zed": 3})

    def count(row):
        no_net.calls.append(row["name"])
        if row["name"] == "Boom":
            raise RuntimeError("overpass down")
        return no_net.counts.get(row["name"], 0)
    import app.server.core.storage.region_tags as m
    monkeypatch.setattr(m, "_count_pistes", count)
    st = _run(client)
    assert st["status"] == "done" and st["error"] is None
    assert st["skipped"] == 2
    assert st["total"] == 5            # TestRegion, Resort, Meadow, Boom, Zed
    assert st["checked"] == 5
    assert st["found"] == 2
    assert "Huge" not in no_net.calls and "Removed" not in no_net.calls
    assert _tags(client, "Resort")["tags"] == ["ski"]
    assert _tags(client, "Resort")["tags_auto"] == ["ski"]
    assert _tags(client, "Zed")["tags"] == ["ski"]      # after the failed Boom
    assert _tags(client, "Meadow")["tags"] == []
    assert _tags(client, "Huge")["tags"] == []
    assert _tags(client, "Removed")["tags"] == []


def test_existing_ski_counts_without_query(client, no_net):
    client.post("/api/regions", json=_box("Have", tags=["ski"]))
    st = _run(client)
    assert st["found"] == 1 and "Have" not in no_net.calls


def test_status_shape_and_unknown(client, no_net):
    st = _run(client)
    assert set(st) == {"task_id", "status", "progress", "checked", "total", "found",
                       "skipped", "message", "error", "alive"}
    assert st["progress"] == 100
    assert client.get("/api/regions/detect-ski/status/nope").status_code == 404


def test_job_visible_at_jobs_endpoint_and_swept_after_ttl(client, no_net):
    st = _run(client)
    body = client.get(f"/api/jobs/{st['task_id']}").json()
    assert body["kind"] == "ski-detect" and body["status"] == "done"
    job = rt._registry.get(st["task_id"])
    job.finished -= rt._registry.ttl + 1
    rt._registry.sweep()                       # a sweep runs when a job starts
    assert client.get(f"/api/jobs/{st['task_id']}").status_code == 404
    assert rt.get_status(st["task_id"]) is None


def test_second_start_joins_running_task(client, no_net, monkeypatch):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(rt, "_count_pistes", lambda row: (gate.wait(5), 0)[1])
    client.post("/api/regions", json=_box("Slow"))
    a = client.post("/api/regions/detect-ski").json()["task_id"]
    b = client.post("/api/regions/detect-ski").json()["task_id"]
    assert a == b
    assert client.post(f"/api/jobs/{a}/cancel").json()["status"] == "cancelled"
    gate.set()
    rt._registry.get(a).thread.join(5)
    st = client.get(f"/api/regions/detect-ski/status/{a}").json()
    assert st["status"] == "cancelled"
