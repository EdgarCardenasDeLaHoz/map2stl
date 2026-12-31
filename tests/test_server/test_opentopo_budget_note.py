"""The terrain route tells the user when the OpenTopography daily budget is used up."""

from app.server.routers._terrain import dem as dem_route


def _usage(calls, budget=50):
    return {"portal.opentopography.org": {"calls_24h": calls, "budget": budget}}


def test_note_when_budget_reached(monkeypatch):
    monkeypatch.setattr("geo2stl.net.usage", lambda: _usage(50))
    note = dem_route._opentopo_budget_note("SRTMGL1")
    assert note and "50 of 50" in note


def test_no_note_under_budget(monkeypatch):
    monkeypatch.setattr("geo2stl.net.usage", lambda: _usage(49))
    assert dem_route._opentopo_budget_note("SRTMGL1") is None


def test_no_note_for_other_sources(monkeypatch):
    monkeypatch.setattr("geo2stl.net.usage", lambda: _usage(80))
    assert dem_route._opentopo_budget_note("COP_AWS") is None
