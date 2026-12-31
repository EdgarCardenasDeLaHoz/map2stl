"""The DEM source registry (F-DEMSOURCES step 1): every source registered, the old metadata
tables rebuilt from it unchanged."""

from __future__ import annotations

import pytest

from geo2stl import copernicus_aws, dem, idee_mdt
from geo2stl.cache_registry import CACHES
from geo2stl.dem_registry import (
    DEM_SOURCES,
    Coverage,
    DemSource,
    UnknownDemSource,
    get_dem_source,
)
from geo2stl.opentopo import OPENTOPO_DATASETS

# DEM_SOURCE_INFO as it stood before the registry (same keys, order and values).
PINNED_INFO = {
    "local": {"label": "Local tile store (GEBCO 2025)", "arcsec": 15, "native_resolution_m": 460},
    "h5_local": {"label": "Local SRTM3 H5", "arcsec": 3, "native_resolution_m": 90},
    **{k: {"label": v["label"], "arcsec": v["arcsec"], "native_resolution_m": v["resolution_m"]}
       for k, v in OPENTOPO_DATASETS.items()},
    "IDEE_MDT": {"label": idee_mdt.LABEL, "arcsec": idee_mdt.ARCSEC,
                 "native_resolution_m": idee_mdt.RESOLUTION_M},
    "COP_AWS": {"label": copernicus_aws.LABEL, "arcsec": 1,
                "native_resolution_m": copernicus_aws.RESOLUTION_M},
}


def test_every_known_id_is_registered():
    assert {"local", "h5_local", "IDEE_MDT", "COP_AWS", *OPENTOPO_DATASETS} == set(DEM_SOURCES)
    assert all(isinstance(s, DemSource) for s in DEM_SOURCES.values())


def test_registry_carries_the_pinned_metadata():
    """The old DEM_SOURCE_INFO table (retired in step 5) is exactly what the registry holds."""
    got = {s.id: {"label": s.label, "arcsec": s.arcsec, "native_resolution_m": s.resolution_m}
           for s in DEM_SOURCES.values()}
    assert got == PINNED_INFO
    assert list(got) == list(PINNED_INFO)


def test_the_retired_views_are_gone():
    assert not hasattr(dem, "DEM_SOURCE_INFO") and not hasattr(dem, "REGIONAL_SOURCES")


def test_every_cache_namespace_is_declared():
    declared = {c.name for c in CACHES}
    for src in DEM_SOURCES.values():
        assert src.cache_namespace is None or src.cache_namespace in declared, src.id


def test_flags():
    assert {s.id for s in DEM_SOURCES.values() if s.needs_key} == set(OPENTOPO_DATASETS)
    assert {s.id for s in DEM_SOURCES.values() if s.shared_base} == {
        "COP_AWS", *OPENTOPO_DATASETS}
    assert {s.id for s in DEM_SOURCES.values() if s.regional} == {"IDEE_MDT"}


def test_unknown_id_raises_not_local():
    with pytest.raises(UnknownDemSource):
        get_dem_source("NOPE")
    assert get_dem_source("local").id == "local"


def test_coverage_of_global_and_regional_sources():
    assert get_dem_source("COP_AWS").coverage(None) == Coverage("global")
    cov = get_dem_source("IDEE_MDT").coverage(None)
    assert cov.kind == "partial" and cov.extents == tuple(idee_mdt.EXTENTS)


def test_opentopo_availability_follows_the_key(monkeypatch):
    from geo2stl import opentopo
    src = get_dem_source("SRTMGL1")
    monkeypatch.setattr(opentopo, "get_api_key", lambda: "k")
    assert src.available() == (True, None)
    monkeypatch.setattr(opentopo, "get_api_key", lambda: None)
    ok, note = src.available()
    assert ok is False and note


# ---- step 2: fetch reads the registry -------------------------------------------------

BBOX = (41.0, 40.9, 2.2, 2.1)


@pytest.mark.parametrize("source_id", [i for i in PINNED_INFO if i != "local"])
def test_fetch_dem_calls_exactly_that_adapters_fetch(monkeypatch, source_id):
    import numpy as np
    calls = []
    for sid, src in DEM_SOURCES.items():
        monkeypatch.setattr(
            src, "fetch", lambda bbox, dim, *, api_key=None, notes=None, _s=sid:
            calls.append(_s) or np.full((4, 4), 5.0), raising=False)
    out = dem.fetch_dem(BBOX, 8, source_id, subtract_water=False)
    assert calls == [source_id] and out.shape == (4, 4)


def test_fetch_layer_data_unknown_id_raises():
    with pytest.raises(UnknownDemSource):
        dem.fetch_layer_data("NOPE", *BBOX, 8)
    with pytest.raises(UnknownDemSource):
        dem.fetch_dem(BBOX, 8, "NOPE")


def test_h5_with_a_missing_store_falls_back_to_srtmgl3(monkeypatch):
    import numpy as np

    def missing(*a, **k):
        raise FileNotFoundError("no store")
    monkeypatch.setattr(dem, "_fetch_h5_with_fallback", missing)
    seen = {}

    def opentopo(n, s, e, w, demtype, api_key, dim):
        seen["demtype"] = demtype
        return np.ones((3, 3))
    monkeypatch.setattr(dem, "fetch_opentopo_dem", opentopo)
    dem.fetch_layer_data("h5_local", *BBOX, 8)
    assert seen["demtype"] == "SRTMGL3"


def test_local_failure_still_returns_the_bbox_aspect_zero_grid(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no tiles")
    monkeypatch.setattr(dem, "fetch_local_dem", boom)
    out = dem.fetch_dem((41.0, 40.0, 2.5, 2.0), 10, "local")
    assert out.shape == (10, 5) and not out.any()


def test_a_registered_test_adapter_is_fetched_with_no_other_edit(monkeypatch):
    import numpy as np

    from geo2stl.dem_adapters.base import BaseDemSource

    class Flat(BaseDemSource):
        id, label, provider, resolution_m, arcsec = "FLAT_TEST", "Flat", "test", 10, 0.3

        def fetch(self, bbox, dim, *, api_key=None, notes=None):
            return np.full((dim, dim), 7.0)
    monkeypatch.setitem(DEM_SOURCES, "FLAT_TEST", Flat())
    assert dem.fetch_layer_data("FLAT_TEST", *BBOX, 6).mean() == 7.0


# ---- step 3: the default choice reads the registry ------------------------------------

def test_default_choice_follows_default_rank_and_the_key():
    assert dem.default_dem_source(True) == "SRTMGL1"
    assert dem.default_dem_source(False) == "COP_AWS"


def test_default_choice_takes_a_registered_regional_source(monkeypatch):
    from unittest import mock

    from geo2stl.dem_adapters.base import BaseDemSource

    class Fine(BaseDemSource):
        id, label, provider, resolution_m, arcsec = "FINE_TEST", "Fine", "test", 1, 0.03
        regional = True

        def covers_whole_box(self, n, s, e, w):
            return True

        def relief_m(self, n, s, e, w):
            return 50.0
    monkeypatch.setitem(DEM_SOURCES, "FINE_TEST", Fine())
    with mock.patch.object(idee_mdt, "covers_whole_box", return_value=True), \
            mock.patch.object(idee_mdt, "relief_m", return_value=50.0):
        assert dem.default_dem_source(False, bbox=BBOX) == "FINE_TEST"   # 1 m beats IDEE's 5 m
