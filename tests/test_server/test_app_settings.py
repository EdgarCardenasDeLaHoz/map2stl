"""app.server.settings: parsers equal the readers they replace (F-CONFIG step 2)."""

import dataclasses
import os
from pathlib import Path

import pytest

from app.server import settings


def test_registry_matches_dataclass():
    fields = {f.name for f in dataclasses.fields(settings.AppSettings)} - {"library"}
    assert {v.field for v in settings.APP_VARS} == fields
    for v in settings.APP_VARS:
        assert getattr(settings.AppSettings(), v.field) == v.default


@pytest.mark.parametrize("value", ["1", "0", "false", "OFF", " no ", "yes", "", None])
def test_usage_log_truth_table(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("MAP2STL_USAGE_LOG", raising=False)
    else:
        monkeypatch.setenv("MAP2STL_USAGE_LOG", value)
    legacy = (value if value is not None else "1").strip().lower() not in ("0", "false", "off", "no")
    assert settings.current().usage_log is legacy


def test_micropolitan_alias(monkeypatch):
    monkeypatch.delenv("MAP2STL_MICROPOLITAN_DIR", raising=False)
    monkeypatch.setenv("STRM2STL_MICROPOLITAN_DIR", "old")
    assert settings.current().micropolitan_dir == "old"
    monkeypatch.setenv("MAP2STL_MICROPOLITAN_DIR", "new")
    assert settings.current().micropolitan_dir == "new"


def test_path_lists(monkeypatch):
    monkeypatch.delenv("MAP2STL_GCODE_DIRS", raising=False)
    assert settings.current().gcode_dirs == ()
    monkeypatch.setenv("MAP2STL_GCODE_DIRS", os.pathsep.join(["a", " ", "b"]))
    assert settings.current().gcode_dirs == (Path("a"), Path("b"))
    monkeypatch.setenv("MAP2STL_PRINTED_DIRS", "  ")
    assert settings.current().printed_dirs == ()


def test_raw_text_vars(monkeypatch):
    monkeypatch.setenv("MAP2STL_CACHE_PRUNE", "true")
    monkeypatch.delenv("MAP2STL_NO_CACHE_MAINTENANCE", raising=False)
    s = settings.current()
    assert s.cache_prune == "true" and s.no_cache_maintenance is None


def test_composes_library_and_override(monkeypatch):
    monkeypatch.setenv("MAP2STL_OFFLINE", "1")
    assert settings.current().library.offline is True
    with settings.override(usage_log=False, offline=False):
        s = settings.current()
        assert s.usage_log is False and s.library.offline is False
    assert settings.current().usage_log is True
    assert settings.current().library.offline is True


def test_config_constants_follow_settings():
    from app.server import config
    assert config.TEST_MODE is True  # tests/conftest.py sets MAP2STL_TEST_MODE=1
    assert config.MICROPOLITAN_STL_DIR.is_absolute()


def test_settings_override_fixture(settings_override):
    from geo2stl import settings as lib
    settings_override(offline=True, usage_log=False)
    assert lib.current().offline is True
    assert settings.current().usage_log is False
