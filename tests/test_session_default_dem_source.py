"""A session resolves its default dem_source at use time, like the app default does."""
from unittest import mock

from app.session._terrain_session._constants import _DEFAULT_SETTINGS, default_settings


def test_no_key_gives_cop_aws():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value=None):
        assert default_settings()["dem"]["dem_source"] == "COP_AWS"


def test_key_gives_srtmgl1():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value="dummy"):
        assert default_settings()["dem"]["dem_source"] == "SRTMGL1"


def test_constant_not_mutated_and_copy_is_independent():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value="dummy"):
        s = default_settings()
    s["dem"]["dim"] = 1
    assert _DEFAULT_SETTINGS["dem"]["dem_source"] == "COP_AWS"
    assert _DEFAULT_SETTINGS["dem"]["dim"] != 1
