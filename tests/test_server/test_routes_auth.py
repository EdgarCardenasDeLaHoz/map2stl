"""/api/auth/* status, tile-store and Earth Engine start (routers/auth.py). No keys, no network."""
import json
import sys
import types

import pytest

from app.server.core.dem import tile_store
from app.server.routers import auth as auth_router


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    monkeypatch.setattr(tile_store, "CONFIG_PATH", p)
    return p


def _status(client, monkeypatch, ee, key):
    monkeypatch.setattr(auth_router, "_check_earth_engine", ee)
    import app.server.config as config
    monkeypatch.setattr(config, "OPENTOPO_API_KEY", key)
    r = client.get("/api/auth/status")
    assert r.status_code == 200
    return r.json()


def test_status_without_keys(client, monkeypatch):
    d = _status(client, monkeypatch, lambda: {"authenticated": False, "error": "Not authenticated"}, None)
    assert d["earth_engine"] == {"authenticated": False, "error": "Not authenticated"}
    assert d["opentopo"] == {"authenticated": False, "error": "No API key configured"}


def test_status_with_keys(client, monkeypatch):
    d = _status(client, monkeypatch, lambda: {"authenticated": True, "error": None}, "fake-key")
    assert d["earth_engine"]["authenticated"] is True
    assert d["opentopo"] == {"authenticated": True, "error": None}
    assert "fake-key" not in json.dumps(d)


def test_check_earth_engine_maps_auth_errors(monkeypatch):
    import geo2stl.sat2stl as sat

    def boom(msg):
        def f():
            raise RuntimeError(msg)
        return f

    monkeypatch.setattr(sat, "initialize_earth_engine", boom("Please authorize access"))
    assert auth_router._check_earth_engine() == {"authenticated": False, "error": "Not authenticated"}
    monkeypatch.setattr(sat, "initialize_earth_engine", boom("quota exceeded"))
    assert auth_router._check_earth_engine() == {"authenticated": False, "error": "quota exceeded"}
    monkeypatch.setattr(sat, "initialize_earth_engine", lambda: None)
    assert auth_router._check_earth_engine() == {"authenticated": True, "error": None}


def test_opentopo_key_empty_is_400(client, cfg):
    assert client.post("/api/auth/opentopo-key", json={"key": "  "}).status_code == 400
    assert client.post("/api/auth/opentopo-key", json={}).status_code == 400
    assert not cfg.exists()


def test_tile_store_status_unconfigured(client, cfg):
    d = client.get("/api/auth/tile-store").json()
    assert d["path"] is None and d["exists"] is False and d["available"] is False
    assert d["tile_count"] == 0 and "No tile folder" in d["note"]


def test_tile_store_status_missing_folder(client, cfg, tmp_path):
    cfg.write_text(json.dumps({"ocean_root": str(tmp_path / "gone")}))
    d = client.get("/api/auth/tile-store").json()
    assert d["exists"] is False and d["available"] is False
    assert "does not exist" in d["note"]


def test_tile_store_save_errors(client, cfg, tmp_path):
    assert client.post("/api/auth/tile-store", json={"path": ""}).status_code == 400
    r = client.post("/api/auth/tile-store", json={"path": str(tmp_path / "nope")})
    assert r.status_code == 400 and r.json()["saved"] is False
    empty = tmp_path / "empty"
    empty.mkdir()
    r = client.post("/api/auth/tile-store", json={"path": str(empty)})
    assert r.status_code == 400 and "No .tif" in r.json()["error"]
    f = tmp_path / "file.txt"
    f.write_text("x")
    r = client.post("/api/auth/tile-store", json={"path": str(f)})
    assert r.status_code == 400 and "Not a folder" in r.json()["error"]
    assert not cfg.exists()


def test_tile_store_save_ok(client, cfg, tmp_path):
    d = tmp_path / "tiles"
    d.mkdir()
    (d / "a.tif").write_bytes(b"x")
    r = client.post("/api/auth/tile-store", json={"path": str(d)})
    assert r.status_code == 200 and r.json()["saved"] is True
    assert json.loads(cfg.read_text())["ocean_root"].endswith("tiles/")


def test_tile_store_browse_unsupported_is_501(client, monkeypatch):
    monkeypatch.setattr(tile_store, "pick_folder", lambda: {"supported": False})
    assert client.post("/api/auth/tile-store/browse").status_code == 501


def test_earth_engine_start_returns_url(client, monkeypatch):
    class Flow:
        def __init__(self, auth_mode):
            assert auth_mode == "notebook"
            self.auth_url = "https://example.test/auth"

    ee = types.ModuleType("ee")
    oauth = types.ModuleType("ee.oauth")
    oauth.Flow = Flow
    ee.oauth = oauth
    monkeypatch.setitem(sys.modules, "ee", ee)
    monkeypatch.setitem(sys.modules, "ee.oauth", oauth)
    r = client.post("/api/auth/earth-engine/start")
    assert r.status_code == 200 and r.json() == {"auth_url": "https://example.test/auth"}


def test_earth_engine_start_failure_is_500(client, monkeypatch):
    class Flow:
        def __init__(self, auth_mode):
            raise RuntimeError("no oauth")

    ee = types.ModuleType("ee")
    oauth = types.ModuleType("ee.oauth")
    oauth.Flow = Flow
    ee.oauth = oauth
    monkeypatch.setitem(sys.modules, "ee", ee)
    monkeypatch.setitem(sys.modules, "ee.oauth", oauth)
    r = client.post("/api/auth/earth-engine/start")
    assert r.status_code == 500 and "no oauth" in r.json()["error"]


def test_earth_engine_complete_errors(client, monkeypatch):
    monkeypatch.setattr(auth_router, "_ee_auth_flow", None)
    assert client.post("/api/auth/earth-engine/complete", json={"code": ""}).status_code == 400
    r = client.post("/api/auth/earth-engine/complete", json={"code": "abc"})
    assert r.status_code == 400 and "No authentication in progress" in r.json()["error"]

    class Flow:
        def save_code(self, code):
            raise ValueError("bad code")

    monkeypatch.setattr(auth_router, "_ee_auth_flow", Flow())
    r = client.post("/api/auth/earth-engine/complete", json={"code": "abc"})
    assert r.status_code == 400 and "bad code" in r.json()["error"]
