"""``/api/settings/*`` response models: bytes unchanged, defaults equal ``app/defaults.py`` (F-APICONTRACT 2)."""

from __future__ import annotations

from fastapi.responses import JSONResponse

from app.api_models.settings import AllSettings, DefaultSettings, RegionDefaults
from app.defaults import REGION_DEFAULTS
from app.server.routers import settings as settings_router


def _old_bytes(content: dict) -> bytes:
    """What the route sent before it had a response model: ``JSONResponse(content=...)``."""
    return JSONResponse(content=content).body


def test_projections_bytes(client):
    r = client.get("/api/settings/projections")
    assert r.content == _old_bytes({"projections": settings_router._load_projections()})


def test_colormaps_bytes(client):
    r = client.get("/api/settings/colormaps")
    assert r.content == _old_bytes({"colormaps": settings_router._list_colormaps()})


def test_datasets_bytes(client):
    r = client.get("/api/settings/datasets")
    assert r.content == _old_bytes({"datasets": settings_router._list_datasets()})


def test_default_bytes(client):
    r = client.get("/api/settings/default")
    assert r.content == _old_bytes({"settings": settings_router._default_region_settings()})
    DefaultSettings.model_validate(r.json())


def test_default_with_box_bytes(client):
    q = {"north": 46.0, "south": 45.9, "east": 7.0, "west": 6.9, "model_height": 40}
    r = client.get("/api/settings/default", params=q)
    box = (46.0, 45.9, 7.0, 6.9)
    assert r.content == _old_bytes({"settings": settings_router._default_region_settings(box, 40.0)})


def test_all_settings_bytes(client):
    r = client.get("/api/settings")
    expected = {
        "projections": settings_router._load_projections(),
        "colormaps": settings_router._list_colormaps(),
        "datasets": settings_router._list_datasets(),
    }
    assert r.content == _old_bytes(expected)
    AllSettings.model_validate(r.json())


def test_model_defaults_equal_region_defaults():
    """The field defaults repeat ``REGION_DEFAULTS``; a change in one without the other fails here."""
    dumped = RegionDefaults().model_dump()
    assert dumped == REGION_DEFAULTS
    assert list(dumped) == list(REGION_DEFAULTS)


def test_payload_has_no_unmodelled_fields():
    from app.defaults import region_defaults

    parsed = RegionDefaults.model_validate(region_defaults())
    assert not parsed.model_extra
    for name in type(parsed).model_fields:
        assert not getattr(parsed, name).model_extra, name
