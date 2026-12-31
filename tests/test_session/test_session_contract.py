"""The SDK's calls match the ``app.api_models`` response models (F-APICONTRACT 8).

``ResponseMismatchWarning`` is an error here, so a server response that drifts from its model fails
the test; outside the tests the SDK only warns and returns the response unchanged.
"""

import warnings

import pytest
from test_session_e2e import _FakeRequests

import app.session._terrain_session._base as _ts_base
import app.session._terrain_session._constants as _ts_constants
import app.session._terrain_session._fetch as _ts_fetch
import app.session._terrain_session._lifecycle as _ts_lifecycle
from app.api_models.settings import DefaultSettings, RegionDefaults
from app.defaults import REGION_DEFAULTS
from app.session._terrain_session._base import ResponseMismatchWarning, _check
from app.session.terrain_session import TerrainSession

pytestmark = pytest.mark.filterwarnings("error::app.session._terrain_session._base.ResponseMismatchWarning")


@pytest.fixture()
def session(client, monkeypatch):
    fake = _FakeRequests(client)
    for mod in (_ts_base, _ts_lifecycle, _ts_fetch, _ts_constants):
        monkeypatch.setattr(mod, "requests", fake, raising=False)
    return TerrainSession(port=0)


def test_check_returns_the_payload_and_warns_on_a_mismatch(caplog):
    good = {"settings": RegionDefaults().model_dump()}
    assert _check(DefaultSettings, good, "x") is good
    bad = {"settings": {"dem": {"dim": "wide"}}}
    with pytest.warns(ResponseMismatchWarning, match=r"GET /api/settings/default.*DefaultSettings"):
        assert _check(DefaultSettings, bad, "GET /api/settings/default") is bad
    assert "does not match DefaultSettings" in caplog.text


def test_settings_and_regions_calls(session):
    session.server_settings()
    session.select("TestRegion")
    session.regions()
    session.create_region("ContractRegion", 46.5, 46.0, 7.5, 7.0)
    session.update_region(description="x")
    session.save_settings()
    session.select("ContractRegion")
    session.delete_region()


def test_fetch_dem_matches_its_model(session):
    session.select("TestRegion")
    session.fetch_dem()
    assert session.dem["dimensions"]


def test_export_start_and_status(session, monkeypatch):
    import app.server.core.export.export_tasks as et
    from app.server.routers import export as export_router

    task = et.ExportTask(task_id="contract-1")
    with et._export_tasks_lock:
        et._export_tasks[task.task_id] = task
    monkeypatch.setattr(export_router, "start_export_task", lambda data, fmt: task.task_id)
    try:
        from app.api_models.export import ExportStarted, ExportStatus

        started = session._api_request("post", "/api/export/start", json={"format": "stl"}, model=ExportStarted)
        assert started == {"task_id": "contract-1"}
        assert session._api_request("get", "/api/export/status/contract-1", model=ExportStatus)["status"] == "running"
    finally:
        with et._export_tasks_lock:
            et._export_tasks.pop(task.task_id, None)


def test_default_settings_come_from_the_model(session):
    """The server's defaults, the module's and ``RegionDefaults`` agree (the drift this plan guards)."""
    _ts_constants.default_settings.cache_clear()
    got = _ts_constants.default_settings("http://127.0.0.1:0")
    _ts_constants.default_settings.cache_clear()
    modeled = RegionDefaults().model_dump()
    for group in REGION_DEFAULTS:
        for key, val in REGION_DEFAULTS[group].items():
            if (group, key) == ("dem", "dem_source"):
                continue
            assert got[group][key] == val == modeled[group][key], (group, key)


def test_a_clean_run_raises_no_warning(session):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        session.select("TestRegion")
        session.fetch_dem()
