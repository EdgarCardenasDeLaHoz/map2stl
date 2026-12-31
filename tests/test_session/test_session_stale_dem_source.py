"""``TerrainSession.select`` replaces a stored DEM source that no longer exists with the default
and keeps a note (F-DEMSOURCES 4a)."""

from __future__ import annotations

import logging

import pytest

pytest.importorskip("IPython")

from app.defaults import region_defaults  # noqa: E402
from app.session._terrain_session._regions import _RegionsMixin  # noqa: E402


class _Stub:
    _base = None

    def __init__(self, saved):
        self._saved = saved

    def _api_request(self, method, path, **kw):
        return {"regions": [{"name": "A", "north": 1, "south": 0, "east": 1, "west": 0}]}

    def _saved_region_settings(self, name):
        return self._saved


def test_stale_id_loads_the_default_with_a_note(caplog):
    stub = _Stub({"dem": {"dem_source": "REMOVED_DEM"}})
    with caplog.at_level(logging.WARNING, logger="app.session.terrain_session"):
        _RegionsMixin.select(stub, "A")
    default = region_defaults()["dem"]["dem_source"]
    assert stub.settings["dem"]["dem_source"] == default
    assert "REMOVED_DEM" in stub.dem_source_note
    assert any("REMOVED_DEM" in r.getMessage() for r in caplog.records)


def test_a_valid_id_is_kept_without_a_note():
    stub = _Stub({"dem": {"dem_source": "COP_AWS"}})
    _RegionsMixin.select(stub, "A")
    assert stub.settings["dem"]["dem_source"] == "COP_AWS" and stub.dem_source_note is None
