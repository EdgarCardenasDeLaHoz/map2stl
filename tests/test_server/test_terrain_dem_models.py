"""``/api/terrain/dem|water-mask|esa-land-cover``: separate GET and POST handlers, one behaviour (F-APICONTRACT 5)."""

from __future__ import annotations

import re

import pytest

from app.api_models.terrain import DemResponse

BOX = {"north": 46.5, "south": 46.0, "east": 7.5, "west": 7.0}
OPTS = {"dim": 60, "projection": "none"}
PATHS = ("dem", "water-mask", "esa-land-cover")


def _mask(text: str) -> str:
    """The handle differs per request; every other byte must match."""
    return re.sub(r'"dem_id":"[^"]*"', '"dem_id":"X"', text)


@pytest.mark.parametrize("path", PATHS)
def test_get_post_query_and_post_body_answer_the_same(client, path):
    url = f"/api/terrain/{path}"
    got = client.get(url, params={**BOX, **OPTS})
    via_query = client.post(url, params={**BOX, **OPTS})
    via_body = client.post(url, json={**BOX, **OPTS})
    assert got.status_code == via_query.status_code == via_body.status_code == 200
    assert _mask(got.text) == _mask(via_query.text) == _mask(via_body.text)


def test_body_wins_over_query_and_missing_body_fields_keep_the_query(client):
    r = client.post("/api/terrain/dem", params={**BOX, **OPTS}, json={"dim": 40})
    assert r.status_code == 200
    assert max(r.json()["dimensions"]) == 40
    r = client.post("/api/terrain/dem", params={**BOX, **OPTS})
    assert max(r.json()["dimensions"]) == 60


def test_dem_payload_matches_its_model(client):
    body = client.get("/api/terrain/dem", params={**BOX, **OPTS}).json()
    parsed = DemResponse.model_validate(body)
    assert not parsed.model_extra


def test_dem_errors_are_unchanged(client):
    r = client.post("/api/terrain/dem", json={**BOX, **OPTS, "dem_source": "nope"})
    assert r.status_code == 400 and "Unknown dem_source" in r.json()["error"]
    r = client.post("/api/terrain/dem", json={"north": 1, "south": 2, "east": 1, "west": 0})
    assert r.status_code == 400


def test_schema_has_one_operation_per_method(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in PATHS:
        item = paths[f"/api/terrain/{path}"]
        assert set(item) == {"get", "post"}
        assert item["get"]["operationId"] != item["post"]["operationId"]
        assert "requestBody" in item["post"]
        assert any(p["name"] == "dim" for p in item["get"]["parameters"])
    ok = paths["/api/terrain/dem"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok == {"$ref": "#/components/schemas/DemResponse"}
    assert {"400", "410", "500"} <= set(paths["/api/terrain/dem"]["post"]["responses"])
