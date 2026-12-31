"""A saved region whose stored DEM source no longer exists opens with the default source and a
note; the stored value is untouched; an explicit API request with the id is still a 400
(F-DEMSOURCES 4a)."""

from __future__ import annotations

from app.defaults import region_defaults


def _default():
    return region_defaults()["dem"]["dem_source"]


def test_grouped_settings_get_the_default_and_a_note(client):
    client.put("/api/regions/TestRegion/settings", json={"dem": {"dem_source": "REMOVED_DEM", "dim": 300}})
    body = client.get("/api/regions/TestRegion/settings").json()
    assert body["settings"]["dem"]["dem_source"] == _default()
    assert body["settings"]["dem"]["dim"] == 300
    assert "REMOVED_DEM" in body["note"]


def test_flat_settings_get_the_default_and_a_note(client):
    client.put("/api/regions/TestRegion/settings", json={"dem_source": "REMOVED_DEM"})
    body = client.get("/api/regions/TestRegion/settings").json()
    assert body["settings"]["dem_source"] == _default() and "REMOVED_DEM" in body["note"]


def test_a_valid_source_has_no_note(client):
    client.put("/api/regions/TestRegion/settings", json={"dem": {"dem_source": "COP_AWS"}})
    body = client.get("/api/regions/TestRegion/settings").json()
    assert body["settings"]["dem"]["dem_source"] == "COP_AWS" and "note" not in body


def test_the_same_id_in_a_dem_request_is_400(client):
    r = client.get("/api/terrain/dem", params={
        "north": 1.0, "south": 0.0, "east": 1.0, "west": 0.0, "dim": 50,
        "dem_source": "REMOVED_DEM"})
    assert r.status_code == 400
