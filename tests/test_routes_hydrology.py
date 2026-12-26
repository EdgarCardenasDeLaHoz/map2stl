"""GET /api/terrain/hydrology: parameter handling and the empty-water result (provider mocked).

/api/terrain/river-lines is covered by test_river_lines.py.
"""
import pytest

import app.server.routers._terrain.hydrology as hy

Q = {"north": 10, "south": 9, "east": 11, "west": 10}


@pytest.fixture
def live(monkeypatch):
    """Leave TEST_MODE so the real fetch path runs, with the fetch replaced."""
    monkeypatch.setattr(hy, "TEST_MODE", False)
    calls = []

    def fake(north, south, east, west, sdim, scale_m, depression_m, source, min_order, order_exponent, width_factor):
        calls.append({"sdim": sdim, "scale_m": scale_m, "source": source, "min_order": min_order,
                      "width_factor": width_factor})
        return None

    monkeypatch.setattr(hy, "_fetch_and_rasterize_hydrology", fake)
    return calls


def test_empty_water_returns_clean_empty_result(client, live):
    r = client.get("/api/terrain/hydrology", params={**Q, "dim": 20})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["feature_count"] == 0 and d["river_grid_values"] == []
    assert d["error"] == "No rivers found in region"
    assert d["source"] == "natural_earth"
    assert len(d["river_grid_dimensions"]) == 2
    assert len(live) == 1


def test_params_are_clamped_and_defaulted(client, live):
    r = client.get("/api/terrain/hydrology", params={
        **Q, "dim": 20, "source": "bogus", "scale_m": 7, "min_order": 99, "width_factor": 500})
    assert r.status_code == 200
    assert r.json()["source"] == "natural_earth"
    c = live[0]
    assert c["source"] == "natural_earth" and c["scale_m"] == 10
    assert c["min_order"] == 9 and c["width_factor"] == 20.0


def test_test_mode_returns_grid(client):
    r = client.get("/api/terrain/hydrology", params={**Q, "dim": 20})
    assert r.status_code == 200
    d = r.json()
    assert d["feature_count"] == 5 and d["river_grid_dimensions"] == [20, 20]
    assert isinstance(d["river_grid_values_b64"], str) and d["river_grid_values_b64"]


@pytest.mark.parametrize("params", [
    {"north": 9, "south": 10, "east": 11, "west": 10, "dim": 20},
    {"north": 10, "south": 9, "east": 11, "west": 10, "dim": 0},
    {"north": 10, "south": 9, "east": 11, "west": 10, "dim": 100000},
    {"south": 9, "east": 11, "west": 10, "dim": 20},
])
def test_invalid_inputs_rejected(client, live, params):
    r = client.get("/api/terrain/hydrology", params=params)
    assert 400 <= r.status_code < 500
    assert live == []


def test_fetch_exception_is_clean_500(client, live, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internals")
    monkeypatch.setattr(hy, "_fetch_and_rasterize_hydrology", boom)
    r = client.get("/api/terrain/hydrology", params={**Q, "dim": 21})
    assert r.status_code == 500
    assert r.json() == {"error": "Hydrology fetch failed"}
