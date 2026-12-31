"""F-ERRORS step 10: TerrainSession raises where it used to turn a failure into 'no data'."""
from unittest.mock import patch

import pytest

from app.session.terrain_session import TerrainSession

BBOX = {"north": 41.40, "south": 41.38, "east": 2.18, "west": 2.16}


def _session():
    s = TerrainSession(port=9999)
    s.bbox = dict(BBOX)
    return s


def test_hydrology_request_failure_raises_not_no_rivers(monkeypatch):
    s = _session()
    monkeypatch.setattr(s, "_ensure_available_for_fetch", lambda *a, **k: None)

    def down(*a, **k):
        raise ConnectionError("server down")
    monkeypatch.setattr(s, "_api_request", down)
    with pytest.raises(ConnectionError):
        s.fetch_hydrology()


def test_every_height_provider_failing_raises():
    s = _session()
    with patch("city2stl.height.providers.wsf3d.WSF3DProvider.fetch_heights",
               side_effect=OSError("tile server down")), \
         patch("city2stl.height.providers.wsf3d.WSF3DProvider.covers", return_value=True):
        with pytest.raises(RuntimeError, match="wsf3d: tile server down"):
            s.fetch_building_heights(providers=["wsf3d"])
