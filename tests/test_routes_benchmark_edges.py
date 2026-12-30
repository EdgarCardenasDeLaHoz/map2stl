"""Benchmark router edge cases (routers/benchmark.py) beyond test_benchmark_router.py."""
import pytest

from app.server.core.city import benchmark_scores as bs
from city2stl.skyline import benchmark_geometry as bm_geo


@pytest.fixture
def empty_bench(tmp_path, monkeypatch):
    monkeypatch.setattr(bm_geo, "BENCHMARK_ROOT", tmp_path / "benchmark")
    monkeypatch.setattr(bs.bm, "benchmark_runs", lambda: tmp_path / "local")
    monkeypatch.setattr(bs, "_RUNS", tmp_path)
    monkeypatch.setenv("MAP2STL_BENCHMARK_SCORES_DIR", str(tmp_path / "scores"))
    monkeypatch.setattr(bm_geo, "REGIONS", {})
    return tmp_path


def test_empty_region_list(client, empty_bench):
    r = client.get("/api/benchmark/regions")
    assert r.status_code == 200
    regs = r.json()["regions"]
    # no saved summaries: only the always-listed regions, none with a score
    assert all(x["mae_m"] is None for x in regs)
    assert "miami" not in [x["id"] for x in regs]


def test_unknown_region_endpoints_404(client, empty_bench):
    assert client.get("/api/benchmark/regions/atlantis").status_code == 404
    assert client.get("/api/benchmark/regions/atlantis/gap").status_code == 404
    r = client.post("/api/benchmark/score", json={"region": "atlantis"})
    assert r.status_code == 404


@pytest.mark.parametrize("body", [{}, {"heights_from": "latest"}, {"region": 5}, {"region": "x", "allow_paid_fetches": "maybe"}])
def test_score_malformed_body_is_422(client, empty_bench, body):
    assert client.post("/api/benchmark/score", json=body).status_code == 422


def test_score_non_json_body_is_422(client, empty_bench):
    r = client.post("/api/benchmark/score", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_usage_shape(client, empty_bench):
    r = client.get("/api/benchmark/usage")
    assert r.status_code == 200 and isinstance(r.json(), dict)
