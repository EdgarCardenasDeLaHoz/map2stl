"""geo2stl.settings: each parser equals the reader it replaces (F-CONFIG step 1)."""

import dataclasses
from pathlib import Path

import pytest

from geo2stl import settings

VALUES = ["1", "0", "true", "TRUE", "yes", "on", "off", "OFF", "no", "false", " 1 ", "", None]


def _legacy_offline(v):
    return (v or "").strip().lower() in {"1", "true", "yes", "on"}


def _legacy_city_cache(v):
    return (v if v is not None else "1").strip().lower() not in ("0", "false", "off", "no")


CASES = {
    "MAP2STL_OFFLINE": ("offline", _legacy_offline),
    "MAP2STL_CITY_CACHE": ("city_cache", _legacy_city_cache),
    "MAP2STL_TEST_MODE": ("test_mode", lambda v: (v if v is not None else "0") == "1"),
    "MAP2STL_SKIP_RESOURCE_WAIT": ("skip_resource_wait", lambda v: v == "1"),
    "MAP2STL_GPU_LOCK": ("gpu_lock_off", lambda v: (v or "").lower() == "off"),
}


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("value", VALUES)
def test_flag_truth_table(monkeypatch, name, value):
    field, legacy = CASES[name]
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)
    assert getattr(settings.current(), field) is legacy(value)


def test_cache_alias_and_precedence(monkeypatch):
    monkeypatch.delenv("MAP2STL_CACHE", raising=False)
    monkeypatch.delenv("STRM2STL_CACHE", raising=False)
    assert settings.current().cache is None
    monkeypatch.setenv("STRM2STL_CACHE", "old")
    assert settings.current().cache == Path("old")
    monkeypatch.setenv("MAP2STL_CACHE", "new")
    assert settings.current().cache == Path("new")
    monkeypatch.setenv("MAP2STL_CACHE", "")  # empty falls through to the alias, like `a or b`
    assert settings.current().cache == Path("old")


@pytest.mark.parametrize("name,field", [
    ("MAP2STL_IMAGES", "images"), ("MAP2STL_NET_USAGE_FILE", "net_usage_file"),
    ("MAP2STL_GOOGLE_USAGE_FILE", "google_usage_file"),
    ("MAP2STL_SKYLINE_REPORTS", "skyline_reports"),
    ("MAP2STL_REGION_REPORTS_DIR", "region_reports_dir"),
    ("MAP2STL_PHOTO_ANNOTATIONS_DIR", "photo_annotations_dir")])
def test_path_vars_unset_empty_set(monkeypatch, name, field):
    monkeypatch.delenv(name, raising=False)
    assert getattr(settings.current(), field) is None
    monkeypatch.setenv(name, "")
    assert getattr(settings.current(), field) is None
    monkeypatch.setenv(name, "somewhere")
    assert str(getattr(settings.current(), field)) == "somewhere"


def test_call_time_change_is_seen(monkeypatch):
    monkeypatch.setenv("MAP2STL_OFFLINE", "0")
    assert settings.current().offline is False
    monkeypatch.setenv("MAP2STL_OFFLINE", "1")
    assert settings.current().offline is True


def test_override_wins_and_restores(monkeypatch):
    monkeypatch.setenv("MAP2STL_OFFLINE", "0")
    with settings.override(offline=True):
        assert settings.current().offline is True
        with settings.override(city_cache=False):
            s = settings.current()
            assert s.offline and not s.city_cache
        assert settings.current().city_cache is True
    assert settings.current().offline is False


def test_override_unknown_field_rejected():
    with pytest.raises(TypeError):
        with settings.override(nope=1):
            pass


def test_registry_matches_dataclass():
    fields = {f.name for f in dataclasses.fields(settings.LibrarySettings)}
    assert {v.field for v in settings.LIBRARY_VARS} == fields
    assert len({v.name for v in settings.LIBRARY_VARS}) == len(settings.LIBRARY_VARS)
    for v in settings.LIBRARY_VARS:
        assert v.parse in settings.PARSERS
        assert getattr(settings.LibrarySettings(), v.field) == v.default
