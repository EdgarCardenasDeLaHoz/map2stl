"""app/server/core/defaults.py: the one set of region defaults (F-DEFAULTS)."""
from unittest import mock

from app.server.core.defaults import REGION_DEFAULTS, region_defaults


def test_returns_a_deep_copy():
    d = region_defaults()
    d["dem"]["dim"] = 1
    d["city"]["layers"].append("x")
    assert REGION_DEFAULTS["dem"]["dim"] == 600
    assert REGION_DEFAULTS["city"]["layers"] == ["buildings", "roads", "waterways"]
    assert REGION_DEFAULTS["dem"]["dem_source"] is None


def test_dem_source_follows_the_key():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value=None):
        assert region_defaults()["dem"]["dem_source"] == "COP_AWS"
    with mock.patch("geo2stl.opentopo.get_api_key", return_value="k"):
        assert region_defaults()["dem"]["dem_source"] == "SRTMGL1"


def test_dem_source_follows_the_box():
    box = (1.0, 0.0, 1.0, 0.0)
    with mock.patch("geo2stl.opentopo.get_api_key", return_value=None), \
            mock.patch("geo2stl.dem_sources.regional_dem_source", return_value="IDEE_MDT") as r:
        assert region_defaults(box, 30.0)["dem"]["dem_source"] == "IDEE_MDT"
        assert r.called


def test_server_values_win():
    d = region_defaults()
    assert d["dem"]["dim"] == 600 and d["projection"]["projection"] == "cosine"
    assert d["view"]["gridlines_show"] is True and d["view"]["gridlines_count"] == 10
    assert (d["export"]["model_height"], d["export"]["base_height"]) == (30.0, 10.0)
    assert d["hydrology"]["width_scale"] == 1.0 and "width_factor" not in d["hydrology"]
    assert d["export"]["z_mode"] == "auto" and d["city"]["panorama_heights"] == "auto"
