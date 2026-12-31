"""``TerrainSession.regions`` reports its row count through the logger, not stdout."""

from __future__ import annotations

import logging

import pytest

pytest.importorskip("IPython")

from app.session._terrain_session._regions import _RegionsMixin  # noqa: E402


class _Stub:
    def _api_request(self, method, path, **kw):
        return {"regions": [{"name": "A", "north": 1, "south": 0, "east": 1, "west": 0}]}


def test_regions_logs_the_count_and_prints_nothing(monkeypatch, caplog, capsys):
    import IPython.display as ipd
    monkeypatch.setattr(ipd, "display", lambda *_a, **_k: None)
    with caplog.at_level(logging.INFO, logger="app.session.terrain_session"):
        df = _RegionsMixin.regions(_Stub())
    assert len(df) == 1
    assert any(r.levelname == "INFO" and "Showing 1 regions" in r.getMessage()
               for r in caplog.records)
    assert capsys.readouterr().out == ""
