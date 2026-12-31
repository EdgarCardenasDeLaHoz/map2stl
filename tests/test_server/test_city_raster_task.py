"""POST /api/cities/raster by city task id, and the raster cache key's feature digest.

The client names the city fetch task instead of uploading the geometry; a changed
building must never be served from a stale cached raster.
"""
import base64
import copy

import numpy as np
import pytest

from app.server.core.city import city_fetch_tasks
from app.server.routers import cities as cities_router

BBOX = {"north": 39.960, "south": 39.950, "east": -75.140, "west": -75.170}
EMPTY = {"type": "FeatureCollection", "features": []}


def _square(w, s, e, n, height):
    return {"type": "Feature",
            "geometry": {"type": "Polygon",
                         "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]},
            "properties": {"height_m": height}}


def _layers(height=10.0):
    return {"buildings": {"type": "FeatureCollection",
                          "features": [_square(-75.165, 39.952, -75.150, 39.958, height)]},
            "roads": EMPTY, "waterways": EMPTY}


def _values(body):
    return np.frombuffer(base64.b64decode(body["values_b64"]), dtype="<f4")


@pytest.fixture
def task():
    t = city_fetch_tasks.CityFetchTask(task_id="raster-task-1")
    t.result = _layers()
    t.status = "done"
    city_fetch_tasks._registry.add(t)
    yield t
    city_fetch_tasks._registry.pop(t.task_id)


def _post(client, **extra):
    return client.post("/api/cities/raster", json={**BBOX, "dim": 20, **extra})


def test_task_path_uses_task_result(client, task):
    body = _post(client, city_task_id=task.task_id)
    assert body.status_code == 200
    by_body = _post(client, **_layers())
    assert by_body.status_code == 200
    assert _values(body.json()).max() == pytest.approx(10.0)
    assert body.json()["values_b64"] == by_body.json()["values_b64"]


def test_task_merges_tower_polygons_like_the_client(client, task):
    task.result = {**_layers(), "towers": {"type": "FeatureCollection", "features": [
        _square(-75.145, 39.953, -75.142, 39.956, 30.0)]}}
    task.__dict__.pop("_raster_inputs", None)
    resp = _post(client, city_task_id=task.task_id)
    assert _values(resp.json()).max() == pytest.approx(30.0)


def test_unknown_task_is_409(client):
    resp = _post(client, city_task_id="nope")
    assert resp.status_code == 409
    assert "expired" in resp.json()["error"]


def test_digest_memoised_on_task(client, task):
    _post(client, city_task_id=task.task_id)
    first = task._raster_inputs
    _post(client, city_task_id=task.task_id)
    assert task._raster_inputs is first


def test_cache_key_follows_building_height(client):
    """Stale-cache regression: same bbox, new height -> new raster."""
    low = _post(client, **_layers(5.0)).json()
    high = _post(client, **_layers(25.0)).json()
    assert _values(low).max() == pytest.approx(5.0)
    assert _values(high).max() == pytest.approx(25.0)
    again = _post(client, **_layers(5.0)).json()     # cache hit for the first one
    assert again["values_b64"] == low["values_b64"]


def test_digest_ignores_irrelevant_properties_and_sees_geometry():
    a = _layers()
    b = copy.deepcopy(a)
    b["buildings"]["features"][0]["properties"]["name"] = "x"
    d = cities_router._features_digest
    assert d(*a.values()) == d(*b.values())
    b["buildings"]["features"][0]["geometry"]["coordinates"][0][1][0] += 1e-5
    assert d(*a.values()) != d(*b.values())


def test_wire_payload_matches_direct_rasterisation(client):
    """values_b64 is the float32 grid of the rasteriser, little-endian, row-major."""
    layers = _layers(12.0)
    body = _post(client, **layers).json()
    from geo2stl.projections import source_dim
    sdim = source_dim(20, (BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"]),
                      "none", False)
    ref = cities_router._rasterize_city_data(
        BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"], sdim,
        layers["buildings"], layers["roads"], layers["waterways"], 1.0, 0.0, -2.0)
    from geo2stl.projections import project_grid
    grid = np.asarray(ref["values"], dtype=np.float32).reshape(ref["height"], ref["width"])
    expected = np.nan_to_num(project_grid(
        grid, BBOX["north"], BBOX["south"], BBOX["east"], BBOX["west"],
        "none", True, categorical=False, maintain_dimensions=False,
        target_dim=20), nan=0.0).astype("<f4")
    assert (body["height"], body["width"]) == expected.shape
    assert base64.b64decode(body["values_b64"]) == expected.tobytes()
    assert body["vmax"] == pytest.approx(float(expected.max()))
    assert set(body) == {"values_b64", "width", "height", "vmin", "vmax", "bbox"}
