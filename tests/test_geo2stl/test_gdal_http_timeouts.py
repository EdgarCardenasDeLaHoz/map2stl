"""Remote GDAL reads carry a total and a connect timeout (no network: rasterio is stubbed)."""
import pytest

from geo2stl import copernicus_aws, net, worldcover


def test_helper_sets_both_timeouts_and_keeps_extras():
    env = net.gdal_http_env(20, VSI_CACHE="TRUE")
    assert env["GDAL_HTTP_TIMEOUT"] == "20"
    assert env["GDAL_HTTP_CONNECTTIMEOUT"] == str(net.GDAL_CONNECT_TIMEOUT_S)
    assert env["GDAL_HTTP_MAX_RETRY"] == "2" and env["VSI_CACHE"] == "TRUE"


class _Stop(Exception):
    pass


@pytest.fixture
def seen(monkeypatch):
    rasterio = pytest.importorskip("rasterio")
    got = {}

    def fake_env(**kw):
        got.update(kw)
        raise _Stop

    monkeypatch.setattr(rasterio, "Env", fake_env)
    monkeypatch.setattr(net, "check", lambda url: None)
    return got


def test_worldcover_read_applies_the_timeouts(seen):
    with pytest.raises(_Stop):
        worldcover._read_block("ESA_WorldCover_10m_2021_v200_N40E000_Map", (0, 40, 1, 41), (8, 8))
    assert seen["GDAL_HTTP_TIMEOUT"] and seen["GDAL_HTTP_CONNECTTIMEOUT"]


def test_copernicus_read_applies_the_timeouts(seen):
    with pytest.raises(_Stop):
        copernicus_aws._read_block(40, 0, "30m", (0, 40, 1, 41), (8, 8))
    assert seen["GDAL_HTTP_TIMEOUT"] and seen["GDAL_HTTP_CONNECTTIMEOUT"]


def test_other_remote_readers_use_the_helper():
    from city2stl.height.providers import google_ob25d
    assert google_ob25d._GDAL_ENV["GDAL_HTTP_CONNECTTIMEOUT"] == str(net.GDAL_CONNECT_TIMEOUT_S)
