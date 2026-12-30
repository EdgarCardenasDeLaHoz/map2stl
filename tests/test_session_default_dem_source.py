"""A session resolves its default dem_source at use time, like the app default does, and
reads every default from the server module (F-DEFAULTS)."""
from unittest import mock

from app.server.core.defaults import REGION_DEFAULTS, region_defaults
from app.session._terrain_session._constants import default_settings


def test_no_key_gives_cop_aws():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value=None):
        assert default_settings()["dem"]["dem_source"] == "COP_AWS"


def test_key_gives_srtmgl1():
    with mock.patch("geo2stl.opentopo.get_api_key", return_value="dummy"):
        assert default_settings()["dem"]["dem_source"] == "SRTMGL1"


def test_copy_is_independent_of_the_module():
    s = default_settings()
    s["dem"]["dim"] = 1
    assert REGION_DEFAULTS["dem"]["dim"] == 600
    assert default_settings()["dem"]["dim"] == 600


def test_server_answer_is_remembered_per_base():
    default_settings.cache_clear()
    resp = mock.Mock()
    resp.json.return_value = {"settings": {"dem": {"dim": 7}}}
    with mock.patch("requests.get", return_value=resp) as get:
        a = default_settings("http://h:1")
        a["dem"]["dim"] = 1
        assert default_settings("http://h:1") == {"dem": {"dim": 7}}
    assert get.call_count == 1
    with mock.patch("requests.get", side_effect=OSError) as get:
        default_settings("http://h:2"), default_settings("http://h:2")
    assert get.call_count == 1
    default_settings.cache_clear()


def test_without_a_server_equals_region_defaults():
    default_settings.cache_clear()
    with mock.patch("requests.get", side_effect=OSError("refused")):
        assert default_settings("http://127.0.0.1:1") == region_defaults()


def test_reads_the_server_at_base():
    default_settings.cache_clear()
    resp = mock.Mock()
    resp.json.return_value = {"settings": {"dem": {"dim": 321}}}
    with mock.patch("requests.get", return_value=resp) as get:
        assert default_settings("http://h:9", timeout=1.5) == {"dem": {"dim": 321}}
    assert get.call_args.args[0] == "http://h:9/api/settings/default"
    assert get.call_args.kwargs["timeout"] == 1.5
    default_settings.cache_clear()


def test_sdk_default_changes():
    d = default_settings()
    assert d["dem"]["dim"] == 600 and d["projection"]["projection"] == "cosine"
    assert d["view"]["gridlines_show"] is True and d["view"]["gridlines_count"] == 10
