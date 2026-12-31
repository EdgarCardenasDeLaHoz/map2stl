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


def test_dem_source_info_view_equals_the_pinned_table():
    assert dem.DEM_SOURCE_INFO == PINNED_INFO
    assert list(dem.DEM_SOURCE_INFO) == list(PINNED_INFO)


def test_regional_sources_view_is_the_idee_module():
    assert dem.REGIONAL_SOURCES == (idee_mdt,)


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
