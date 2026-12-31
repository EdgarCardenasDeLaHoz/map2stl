"""Payloads of the terrain layer, vector and city routes fit their ``app.api_models`` models (F-APICONTRACT 9a).

These routes return ``JSONResponse`` (large grids, free-form GeoJSON), so the models document the
body in OpenAPI and this test checks them against the real payloads.
"""

from __future__ import annotations

import pytest

from app.api_models import cities as c
from app.api_models import terrain as t

BOX = {"north": 46.5, "south": 46.0, "east": 7.5, "west": 7.0}
OPTS = {"dim": 60, "projection": "none"}


def _get(client, path, **params):
    r = client.get(path, params={**BOX, **OPTS, **params})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("path, model", [
    ("/api/terrain/water-mask", t.WaterMaskResponse),
    ("/api/terrain/esa-land-cover", t.EsaLandCoverResponse),
    ("/api/terrain/borders", t.BordersResponse),
    ("/api/terrain/trails", t.TrailsResponse),
])
def test_terrain_layer_payloads(client, path, model):
    parsed = model.model_validate(_get(client, path))
    assert parsed.model_extra == {} or path.endswith("esa-land-cover")


def test_esa_refined_is_documented(client):
    body = _get(client, "/api/terrain/esa-land-cover", refine="true")
    t.EsaLandCoverResponse.model_validate(body)


def test_sources_payload(client):
    parsed = t.TerrainSources.model_validate(client.get("/api/terrain/sources").json())
    assert parsed.sources and not parsed.model_extra


def test_city_small_routes(client):
    c.CityCached.model_validate(_get(client, "/api/cities/cached"))
    c.Google3dAvailable.model_validate(client.get("/api/cities/google3d-available").json())
    c.SurveySources.model_validate(_get(client, "/api/cities/survey-sources"))
    c.HeightReports.model_validate(_get(client, "/api/cities/height-reports"))


def test_city_status_model_matches_a_task_snapshot():
    from app.server.core.city.city_fetch_tasks import CityFetchTask

    task = CityFetchTask(task_id="t1", params={"diagonal_km": 2.5})
    task.layer_states = {"buildings": "fetching", "roads": "pending"}
    parsed = c.CityFetchStatus.model_validate(task.snapshot())
    assert [x.state for x in parsed.layers] == ["fetching", "pending"]
    assert not parsed.model_extra


def test_documented_in_the_schema(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path, name in [("/api/cities/raster", "CityRaster"), ("/api/terrain/trails", "TrailsResponse"),
                       ("/api/terrain/water-mask", "WaterMaskResponse")]:
        item = paths[path]
        op = item.get("post") or item["get"]
        ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
        assert ref.endswith(name)
