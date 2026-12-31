"""F-ERRORS step 6a: the regions and auth routes no longer swallow every exception.

A database fault still answers 500 ``{"error"}``; a bug (any other type) is no longer turned into
that answer; an unreadable ``config.json`` is a 503 from the domain-error handler; a body that is
not JSON is a 400 with a ``code``.
"""

from __future__ import annotations

import sqlite3

import pytest

from app.server.core.dem import tile_store
from app.server.routers import auth as auth_router
from app.server.routers import regions as regions_router


def test_region_list_database_fault_is_500_with_the_message(client, monkeypatch):
    def boom():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(regions_router, "_ensure_db", boom)
    r = client.get("/api/regions")
    assert r.status_code == 500 and r.json()["detail"] == "disk I/O error"


def test_region_list_bug_is_not_swallowed(client, monkeypatch):
    monkeypatch.setattr(regions_router, "_row_to_region", lambda row: (_ for _ in ()).throw(RuntimeError("bug")))
    client.post("/api/regions", json={"name": "A", "north": 2, "south": 1, "east": 2, "west": 1})
    with pytest.raises(RuntimeError, match="bug"):
        client.get("/api/regions")


@pytest.mark.parametrize("method, url, kwargs", [
    ("delete", "/api/regions/A", {}),
    ("get", "/api/regions/A/settings", {}),
])
def test_region_database_faults_answer_500(client, monkeypatch, method, url, kwargs):
    def boom():
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(regions_router, "_ensure_db", boom)
    r = getattr(client, method)(url, **kwargs)
    assert r.status_code == 500 and r.json()["detail"] == "locked"


def test_save_settings_with_a_body_that_is_not_json_is_400_with_a_code(client):
    client.post("/api/regions", json={"name": "A", "north": 2, "south": 1, "east": 2, "west": 1})
    r = client.put("/api/regions/A/settings", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 400
    body = r.json()
    assert (body["error"], body["detail"], body["code"]) == ("Body must be JSON", "Body must be JSON", "InputError")


@pytest.fixture
def broken_config(tmp_path, monkeypatch):
    p = tmp_path / "config.json"
    p.write_text("{not json")
    monkeypatch.setattr(tile_store, "CONFIG_PATH", p)
    return p


def test_unreadable_config_is_503_not_500(client, broken_config):
    r = client.post("/api/auth/opentopo-key", json={"key": "abc"})
    assert r.status_code == 503 and r.json()["code"] == "ConfigUnreadableError"
    assert broken_config.read_text() == "{not json"


def test_opentopo_key_write_failure_is_500(client, tmp_path, monkeypatch):
    def boom(updates):
        raise PermissionError("read-only")

    monkeypatch.setattr(tile_store, "update_config", boom)
    r = client.post("/api/auth/opentopo-key", json={"key": "abc"})
    assert r.status_code == 500 and r.json()["detail"] == "read-only"


def test_tile_store_bug_is_not_swallowed(client, monkeypatch):
    def boom(path):
        raise KeyError("bug")

    monkeypatch.setattr(tile_store, "set_path", boom)
    with pytest.raises(KeyError):
        client.post("/api/auth/tile-store", json={"path": "x"})


def test_rebind_failure_is_only_an_import_error(monkeypatch):
    # _apply_opentopo_key keeps working when app.server.config cannot be imported.
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "app.server" and a and a[2] and "config" in a[2]:
            raise ImportError("no config")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    monkeypatch.setattr(auth_router, "set_opentopo_api_key", lambda key: None)
    monkeypatch.setattr(auth_router.opentopo, "set_api_key", lambda key: None)
    assert auth_router._apply_opentopo_key("k") is True
