"""``/api/regions/*`` response models: bytes equal the pre-model output, and each payload validates (F-APICONTRACT 3)."""

from __future__ import annotations

import json

from fastapi.responses import JSONResponse

from app.api_models import regions as m
from app.server.core.storage.db import get_db
from app.server.routers import regions as router_mod

BOX = {"north": 46.5, "south": 46.0, "east": 7.5, "west": 7.0}


def _old(content: dict) -> bytes:
    """What the routes sent before they had a response model: ``JSONResponse(content=...)``."""
    return JSONResponse(content=content).body


def _create(client, name="Alpha", **extra):
    return client.post("/api/regions", json={"name": name, "label": "Europe", **BOX, **extra})


def test_create_bytes_without_parameters(client):
    r = _create(client)
    assert r.status_code == 201
    from app.server.core.validation import model_to_dict
    from app.server.schemas import RegionParameters

    expected = {**BOX, "name": "Alpha", "description": None, "label": "Europe",
                "parameters": model_to_dict(RegionParameters()),
                "tags": [], "tags_auto": [], "tags_removed": []}
    # Key order is the model order of RegionCreate: box, name, description, label, parameters, tags...
    assert r.content == _old(expected)
    m.RegionSaved.model_validate(r.json())


def test_create_bytes_with_parameters_and_tags(client):
    params = {"dim": 300, "depth_scale": 1, "water_scale": 0.1, "height": 12.5, "base": 3,
              "subtract_water": False, "sat_scale": 250}
    r = _create(client, parameters=params, tags=["ski"], tags_auto=["ski"])
    assert r.status_code == 201
    body = json.loads(r.content)
    assert r.content == _old(body)
    assert body["parameters"] == {**params, "depth_scale": 1.0, "base": 3.0}
    m.RegionSaved.model_validate(body)


def test_list_bytes(client):
    _create(client, "Beta")
    _create(client, "Alpha", tags=["ski"])
    r = client.get("/api/regions")
    with get_db() as conn:
        rows = conn.execute(
            "SELECT name, label, description, north, south, east, west, "
            "dim, depth_scale, water_scale, height, base, subtract_water, sat_scale, notes, "
            "tags, tags_auto, tags_removed FROM regions ORDER BY name").fetchall()
    expected = {"regions": [router_mod._row_to_region(row) for row in rows]}
    assert r.content == _old(expected)
    parsed = m.RegionList.model_validate(r.json())
    assert {"Alpha", "Beta"} <= {x.name for x in parsed.regions}
    assert not any(x.model_extra or x.parameters.model_extra for x in parsed.regions)


def test_update_bytes(client):
    _create(client)
    r = client.put("/api/regions/Alpha", json={"name": "Alpha2", "label": "X", **BOX})
    assert r.status_code == 200
    body = json.loads(r.content)
    assert r.content == _old(body)
    assert body["name"] == "Alpha2" and body["parameters"] is None
    m.RegionSaved.model_validate(body)


def test_notes_bytes(client):
    _create(client)
    r = client.put("/api/regions/Alpha/notes", json={"notes": "caf\u00e9 \u2013 ok"})
    assert r.content == _old({"status": "saved", "name": "Alpha", "notes": "caf\u00e9 \u2013 ok"})
    m.RegionNotesSaved.model_validate(r.json())
    r = client.get("/api/regions/Alpha/notes")
    assert r.content == _old({"name": "Alpha", "notes": "caf\u00e9 \u2013 ok"})
    m.RegionNotes.model_validate(r.json())


def test_settings_bytes(client):
    _create(client)
    blob = {"dem": {"dim": 400, "dem_source": "SRTMGL1", "depth_scale": 1}, "view": {"colormap": "gray"}, "x": [1, 2.5]}
    r = client.put("/api/regions/Alpha/settings", json=blob)
    assert r.content == _old({"status": "saved", "name": "Alpha", "settings": blob})
    m.RegionSettingsSaved.model_validate(r.json())
    r = client.get("/api/regions/Alpha/settings")
    assert r.content == _old({"name": "Alpha", "settings": blob})
    r2 = client.get("/api/regions/Nope/settings")
    assert r2.content == _old({"name": "Nope", "settings": {}})
    m.RegionSettings.model_validate(r2.json())


def test_settings_note_is_kept(client, monkeypatch):
    _create(client)
    client.put("/api/regions/Alpha/settings", json={"dem": {"dem_source": "GONE_DEM"}})
    r = client.get("/api/regions/Alpha/settings")
    body = r.json()
    assert list(body) == ["name", "settings", "note"]
    m.RegionSettings.model_validate(body)


def test_delete_bytes(client):
    _create(client)
    r = client.delete("/api/regions/Alpha")
    assert r.content == _old({"status": "deleted", "name": "Alpha"})
    m.RegionDeleted.model_validate(r.json())


def test_landmarks_bytes(client):
    _create(client)
    spec = {"kind": "height", "height_m": 30}
    r = client.put("/api/regions/Alpha/landmarks/way/123", json=spec)
    assert r.status_code == 200
    body = json.loads(r.content)
    assert r.content == _old({"status": "saved", "name": "Alpha", "osm_id": "way/123", "override": body["override"]})
    m.LandmarkSaved.model_validate(body)
    r = client.get("/api/regions/Alpha/landmarks")
    assert r.content == _old({"name": "Alpha", "overrides": {"way/123": body["override"]}})
    m.LandmarkList.model_validate(r.json())
    r = client.get("/api/regions/Alpha/landmark-parts")
    body = json.loads(r.content)
    assert r.content == _old(body)
    m.LandmarkPartPatches.model_validate(body)
    r = client.delete("/api/regions/Alpha/landmarks/way/123")
    assert r.content == _old({"status": "deleted", "name": "Alpha", "osm_id": "way/123"})
    m.LandmarkDeleted.model_validate(r.json())


def test_printed_bytes(client, monkeypatch):
    report = {"status": "done",
              "regions": {"Alpha": {"files": [
                  {"name": "Alpha.3mf", "kind": "3mf", "mtime": 1700000000, "size_mm": [100.0, 80, 12.5]},
                  {"name": "Alpha", "kind": "gcode", "mtime": 1700000001, "size_mm": None, "tiles": 4}],
                  "primary": "Alpha.3mf"}},
              "unmatched": ["x.stl"]}
    monkeypatch.setattr(router_mod, "printed_report", lambda names: report)
    r = client.get("/api/regions/printed")
    assert r.content == _old(report)
    m.PrintedModels.model_validate(r.json())


def test_detect_ski_bytes(client, monkeypatch):
    monkeypatch.setattr(router_mod, "start_detect_ski", lambda: "t1")
    r = client.post("/api/regions/detect-ski")
    assert r.content == _old({"task_id": "t1"})
    status = {"task_id": "t1", "status": "running", "progress": 40, "checked": 3, "total": 10,
              "found": 1, "skipped": 0, "message": "x", "error": None, "alive": True}
    monkeypatch.setattr(router_mod, "get_status", lambda tid: status if tid == "t1" else None)
    r = client.get("/api/regions/detect-ski/status/t1")
    assert r.content == _old(status)
    m.DetectSkiStatus.model_validate(r.json())
    assert client.get("/api/regions/detect-ski/status/zz").status_code == 404


def test_errors_keep_their_body(client):
    r = client.get("/api/regions/Missing/notes")
    assert r.status_code == 404
    assert r.content == _old({"error": "Region 'Missing' not found"})
    assert client.delete("/api/regions/Missing").status_code == 404
