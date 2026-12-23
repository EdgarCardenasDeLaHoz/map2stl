"""Earth Engine not authenticated: fail at once, remember it, and never download.

No real Earth Engine or network call is made; ``ee`` is a stub.
"""
import sys
import time
import types

import pytest

from geo2stl import sat2stl as sat


@pytest.fixture(autouse=True)
def _clean_status():
    sat.reset_earth_engine_status_cache()
    yield
    sat.reset_earth_engine_status_cache()


def _stub_ee(monkeypatch, init):
    monkeypatch.setitem(sys.modules, "ee", types.SimpleNamespace(Initialize=init))


def test_no_credentials_fails_without_calling_ee(monkeypatch):
    calls = []
    _stub_ee(monkeypatch, lambda: calls.append(1))
    monkeypatch.setattr(sat, "earth_engine_credentials_present", lambda: False)
    t0 = time.time()
    with pytest.raises(RuntimeError, match="not authenticated"):
        sat.initialize_earth_engine()
    assert time.time() - t0 < 1
    assert calls == []


def test_failure_is_remembered_then_retried_after_ttl(monkeypatch):
    calls = []
    present = {"v": False}
    monkeypatch.setattr(sat, "earth_engine_credentials_present", lambda: present["v"])
    _stub_ee(monkeypatch, lambda: calls.append(1))
    for _ in range(3):
        with pytest.raises(RuntimeError):
            sat.initialize_earth_engine()
    present["v"] = True   # credentials appear, but the failure is still remembered
    with pytest.raises(RuntimeError):
        sat.initialize_earth_engine()
    assert calls == []
    sat._ee_status_cache["checked_at"] -= sat._EE_STATUS_TTL_S + 1
    sat.initialize_earth_engine()
    assert calls == [1]


def test_reset_after_authentication_retries(monkeypatch):
    present = {"v": False}
    monkeypatch.setattr(sat, "earth_engine_credentials_present", lambda: present["v"])
    _stub_ee(monkeypatch, lambda: None)
    with pytest.raises(RuntimeError):
        sat.initialize_earth_engine()
    present["v"] = True
    sat.reset_earth_engine_status_cache()   # what /api/auth/earth-engine/complete does
    sat.initialize_earth_engine()
    assert sat._ee_status_cache["ok"] is True


def test_authenticated_behaviour_unchanged(monkeypatch):
    calls = []
    monkeypatch.setattr(sat, "earth_engine_credentials_present", lambda: True)
    _stub_ee(monkeypatch, lambda: calls.append(1))
    sat.initialize_earth_engine()
    sat.initialize_earth_engine()
    assert calls == [1]


def test_refused_fresh_session_is_not_retried(monkeypatch, tmp_path):
    """Initialise succeeded a moment ago, getThumbURL is refused: one attempt, not two."""
    calls = {"thumb": 0, "init": 0}

    class _Img:
        def toUint8(self): return self
        def toInt16(self): return self
        def clip(self, _r): return self
        def select(self, _b): return self
        def getThumbURL(self, _t):
            calls["thumb"] += 1
            raise RuntimeError("Please authorize access to your Earth Engine account")

    fake = types.SimpleNamespace(
        Initialize=lambda: calls.__setitem__("init", calls["init"] + 1),
        Reset=lambda: None,
        Image=lambda _id: _Img(),
        Geometry=types.SimpleNamespace(Rectangle=lambda *a, **k: None))
    monkeypatch.setitem(sys.modules, "ee", fake)
    monkeypatch.setattr(sat, "earth_engine_credentials_present", lambda: True)
    with pytest.raises(RuntimeError, match="authorize"):
        sat._ee_download(1, 0, 1, 0, 10, "esa", False, tmp_path / "x", tmp_path / "y")
    assert calls == {"thumb": 1, "init": 1}
    assert sat._ee_status_cache["ok"] is False
    with pytest.raises(RuntimeError):      # remembered: no further ee call
        sat.initialize_earth_engine()
    assert calls["init"] == 1


def test_credentials_check_sees_env_and_file(monkeypatch, tmp_path):
    monkeypatch.delenv("EARTHENGINE_TOKEN", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setenv("EARTHENGINE_TOKEN", "x")
    assert sat.earth_engine_credentials_present()
