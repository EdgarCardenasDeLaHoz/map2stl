"""Payloads of the auth, usage, reports, guides, cache, geocode, recipes and diagnostics routes fit
their models (F-APICONTRACT 9f). Fixtures come from the existing router tests; nothing leaves the machine."""

from __future__ import annotations

import json

import pytest
from test_guides_router import sop_dir  # noqa: F401  (fixture)
from test_reports_router import reg_tree, report_tree  # noqa: F401  (fixtures)
from test_usage_router import usage_dir  # noqa: F401  (fixture)

from app.api_models import auth as am
from app.api_models import cache as cm
from app.api_models import diagnostics as dm
from app.api_models import geocode as gm
from app.api_models import guides as guide_m
from app.api_models import recipes as rm
from app.api_models import reports as repm
from app.api_models import usage as um
from app.server.core.dem import tile_store
from app.server.routers import auth as auth_router
from app.server.routers import geocode as geocode_router


def test_auth_payloads(client, monkeypatch, tmp_path):
    monkeypatch.setattr(auth_router, "_check_earth_engine", lambda: {"authenticated": False, "error": "Not authenticated"})
    assert not am.AuthStatus.model_validate(client.get("/api/auth/status").json()).model_extra
    monkeypatch.setattr(tile_store, "CONFIG_PATH", tmp_path / "config.json")
    saved = client.post("/api/auth/opentopo-key", json={"key": "k"}).json()
    assert not am.KeySaved.model_validate(saved).model_extra
    status = client.get("/api/auth/tile-store").json()
    assert not am.TileStoreStatus.model_validate(status).model_extra
    rejected = client.post("/api/auth/tile-store", json={"path": str(tmp_path / "none")})
    assert rejected.status_code == 400 and not am.TileStoreRejected.model_validate(rejected.json()).model_extra
    assert am.FolderPicked.model_validate({"supported": False, "error": "no display"}).supported is False


def test_usage_payloads(client, usage_dir):  # noqa: F811
    written = client.post("/api/usage", json={"session": "s", "events": [{"type": "click"}]}).json()
    assert not um.UsageWritten.model_validate(written).model_extra
    assert not um.UsageStatus.model_validate(client.get("/api/usage/status").json()).model_extra
    assert not um.GoogleUsage.model_validate(client.get("/api/usage/google").json()).model_extra
    assert not um.NetUsage.model_validate(client.get("/api/usage/net").json()).model_extra


def test_reports_payloads(client, report_tree, reg_tree):  # noqa: F811
    idx = client.get("/api/reports/index").json()
    assert not repm.ReportsIndex.model_validate(idx).model_extra
    reg = client.get("/api/reports/registration").json()
    assert not repm.RegistrationInventory.model_validate(reg).model_extra


def test_heights_summary_payload(client, tmp_path, monkeypatch):
    from app.server.routers import reports as reports_router
    d = tmp_path / "R_skyline_report"
    d.mkdir()
    (d / "heights.json").write_text(json.dumps({"region": "R", "buildings": [
        {"effective_height_m": 20.0, "effective_height_source": "tag"}]}))
    monkeypatch.setitem(reports_router._ROOTS, "region", tmp_path)
    r = client.get("/api/reports/heights/R_skyline_report").json()
    parsed = repm.HeightsSummary.model_validate(r)
    assert not parsed.model_extra and parsed.n_buildings == 1


def test_guides_payloads(client, sop_dir):  # noqa: F811
    listing = client.get("/api/guides").json()
    assert all(not guide_m.GuideSummary.model_validate(g).model_extra for g in listing)
    guide = guide_m.Guide.model_validate(client.get(f"/api/guides/{listing[0]['slug']}").json())
    assert not guide.model_extra and guide.toc


def test_cache_payloads(client):
    assert not cm.CacheStatus.model_validate(client.get("/api/cache").json()).model_extra
    assert not cm.CachePruned.model_validate(client.post("/api/cache/prunes").json()).model_extra
    region = client.delete("/api/cache/region", params={"north": 2, "south": 1, "east": 2, "west": 1}).json()
    assert not cm.RegionCacheCleared.model_validate(region).model_extra
    assert not cm.CacheCleared.model_validate(client.delete("/api/cache").json()).model_extra


def test_geocode_payloads(client, monkeypatch):
    monkeypatch.setattr(geocode_router._geocode, "search_places", lambda q, n: [{"name": "X", "lat": 1, "lon": 2}])
    got = client.get("/api/geocode", params={"q": "x"}).json()
    assert not gm.GeocodeResults.model_validate(got).model_extra
    monkeypatch.setattr(geocode_router._landmarks, "edge_landmarks", lambda *a: [])
    edge = client.get("/api/geocode/edge-landmarks",
                      params={"north": 1.01, "south": 1.0, "east": 2.01, "west": 2.0}).json()
    assert not gm.EdgeLandmarks.model_validate(edge).model_extra


def test_recipe_and_diagnostics_payloads(client):
    from test_recipe import _recipe
    r = client.post("/api/recipes/import", files={"file": ("r.json", json.dumps(_recipe()).encode())}).json()
    assert not rm.RecipeImported.model_validate(r).model_extra
    d = client.get("/api/diagnostics", params={"north": 2, "south": 1, "east": 2, "west": 1}).json()
    parsed = dm.Diagnostics.model_validate(d)
    assert not parsed.model_extra and parsed.region_probe is not None
    assert not dm.Diagnostics.model_validate(client.get("/api/diagnostics").json()).region_probe


@pytest.mark.parametrize("path, method, status", [
    ("/api/auth/opentopo-key", "post", "503"),
    ("/api/usage", "post", "413"),
    ("/api/recipes/import", "post", "400"),
    ("/api/geocode", "get", "502"),
])
def test_schema_declares_error_responses(client, path, method, status):
    assert status in client.get("/openapi.json").json()["paths"][path][method]["responses"]
