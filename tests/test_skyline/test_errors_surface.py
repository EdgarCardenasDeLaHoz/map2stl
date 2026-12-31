"""F-ERRORS step 11: narrowed skyline handlers skip the expected faults and say so."""

from pathlib import Path

import pytest

from skyline import region_data


def _site(tmp_path, monkeypatch, text):
    sites = tmp_path / "sites"
    sites.mkdir()
    (sites / "x.json").write_text(text, encoding="utf-8")
    monkeypatch.setattr(region_data, "__file__", str(tmp_path / "region_data.py"))


def test_unreadable_site_config_is_announced(tmp_path, monkeypatch, capsys):
    _site(tmp_path, monkeypatch, "{not json")
    assert region_data._read_site_config("x") == {}
    assert "[site_config] x.json unreadable" in capsys.readouterr().out


def test_site_config_other_faults_propagate(tmp_path, monkeypatch):
    _site(tmp_path, monkeypatch, "{}")
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        region_data._read_site_config("x")


def test_malformed_sign_secret_returns_unsigned_url(monkeypatch):
    from skyline import streetview_io as sv
    monkeypatch.setenv("GOOGLE_MAPS_SIGN_SECRET", "abcde")
    url = "https://maps.googleapis.com/maps/api/streetview?size=1x1&key=k"
    fn = next(getattr(sv, n) for n in dir(sv) if n.startswith("_sign") or n == "sign_url")
    assert fn(url) == url


# --- 11b: silent handlers narrowed or logged ---------------------------------------------

def test_ring_of_skips_a_geometry_without_a_ring_only():
    from types import SimpleNamespace

    from skyline.survey_publish import _ring_of
    assert _ring_of(SimpleNamespace(geometry=None)) is None            # AttributeError: no ring

    class Boom:
        @property
        def exterior(self):
            raise RuntimeError("not a geometry fault")
    with pytest.raises(RuntimeError):
        _ring_of(SimpleNamespace(geometry=Boom()))


def test_bad_street_view_url_is_logged_at_debug(caplog):
    import logging

    from skyline import streetview_io as sv
    with caplog.at_level(logging.DEBUG):
        assert sv.parse_streetview_url("https://example.com/?lat=x") is None
    assert "Street View URL parse failed" in caplog.text


def test_parse_height_ignores_unparsable_value_only():
    from skyline.region_data import _parse_height
    assert _parse_height({"height_m": "tall", "height": "12"}) >= 0.0   # unparsable value: tags win
