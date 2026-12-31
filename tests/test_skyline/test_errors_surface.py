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
