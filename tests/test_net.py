"""geo2stl.net: policy, retries, rate limit, budgets, offline. No sockets: _send is faked."""
import pytest

from geo2stl import net


class Resp:
    def __init__(self, status=200):
        self.status_code = status
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(net._geo_cache, "CACHE_ROOT", tmp_path)
    monkeypatch.delenv("MAP2STL_NET_USAGE_FILE", raising=False)
    monkeypatch.delenv(net.OFFLINE_ENV, raising=False)
    monkeypatch.setattr(net, "_under_pytest", lambda: False)   # let retries run
    monkeypatch.setattr(net, "_last_call", {})
    monkeypatch.setattr(net, "_counts", {})
    state = {"tmp": str(tmp_path), "sent": [], "sleeps": [], "t": 1000.0, "statuses": []}

    def send(method, url, **kw):
        state["sent"].append((method, url, kw))
        return Resp(state["statuses"].pop(0) if state["statuses"] else 200)

    def sleep(s):
        state["sleeps"].append(s)
        state["t"] += s

    monkeypatch.setattr(net, "_send", send)
    monkeypatch.setattr(net, "_sleep", sleep)
    monkeypatch.setattr(net, "_clock", lambda: state["t"])
    monkeypatch.setattr(net, "_now", lambda: state["t"])
    return state


def test_timeout_default_and_user_agent(env):
    net.request("GET", "https://example.org/x")
    kw = env["sent"][0][2]
    assert kw["timeout"] == net.DEFAULT_POLICY.timeout
    assert kw["headers"]["User-Agent"] == net.USER_AGENT


def test_caller_timeout_and_user_agent_win(env):
    net.request("GET", "https://example.org/x", timeout=3, headers={"user-agent": "mine"})
    kw = env["sent"][0][2]
    assert kw["timeout"] == 3 and kw["headers"] == {"user-agent": "mine"}


def test_retry_on_503_then_success(env):
    env["statuses"] = [503, 200]
    r = net.request("GET", "https://example.org/x")
    assert r.status_code == 200 and len(env["sent"]) == 2 and env["sleeps"] == [1.0]


def test_no_retry_on_404(env):
    env["statuses"] = [404]
    assert net.request("GET", "https://example.org/x").status_code == 404
    assert len(env["sent"]) == 1


def test_connection_error_is_not_retried(env, monkeypatch):
    calls = []

    def boom(method, url, **kw):
        calls.append(url)
        raise ConnectionError("down")

    monkeypatch.setattr(net, "_send", boom)
    with pytest.raises(ConnectionError):
        net.request("GET", "https://example.org/x")
    assert len(calls) == 1


def test_no_retries_under_pytest(env, monkeypatch):
    monkeypatch.undo()                      # restore the real _under_pytest (true here)
    sent = []
    monkeypatch.setattr(net._geo_cache, "CACHE_ROOT", net._geo_cache.CACHE_ROOT)
    monkeypatch.setattr(net, "_send", lambda m, u, **k: sent.append(u) or Resp(503))
    monkeypatch.setattr(net, "usage_path", lambda: net.Path(env["tmp"]) / "u.json")
    assert net.request("GET", "https://example.org/x").status_code == 503
    assert len(sent) == 1


def test_retries_give_up_and_return_last_response(env):
    env["statuses"] = [503, 503, 503, 503]
    assert net.request("GET", "https://example.org/x").status_code == 503
    assert len(env["sent"]) == 3 and env["sleeps"] == [1.0, 2.0]


def test_min_interval_spacing(env):
    for _ in range(3):
        net.request("GET", "https://nominatim.openstreetmap.org/search")
    assert env["sleeps"] == [1.0, 1.0]
    env["t"] += 5
    net.request("GET", "https://nominatim.openstreetmap.org/search")
    assert env["sleeps"] == [1.0, 1.0]


def test_budget_counts_roll_after_24h(env):
    for _ in range(3):
        net.request("GET", "https://portal.opentopography.org/API/x")
    assert net.usage()["portal.opentopography.org"] == {"calls_24h": 3, "budget": 50}
    env["t"] += net.WINDOW_S + 1
    assert net.usage() == {}


def test_51st_opentopography_call_warns_and_still_sends(env, caplog):
    for _ in range(50):
        net.request("GET", "https://portal.opentopography.org/API/x")
    assert net.budget_warnings() == []
    with caplog.at_level("WARNING", logger="geo2stl.net"):
        r = net.request("GET", "https://portal.opentopography.org/API/x")
    assert r.status_code == 200 and len(env["sent"]) == 51
    warns = net.budget_warnings()
    assert len(warns) == 1 and warns[0]["host"] == "portal.opentopography.org"
    assert "budget" in caplog.text
    assert net.counters()["portal.opentopography.org"] == 51
    env["t"] += net.WINDOW_S + 1
    assert net.budget_warnings() == []


def test_block_action_raises_before_sending(env, monkeypatch):
    monkeypatch.setitem(net.POLICIES, "capped.example",
                        net.HostPolicy(daily_budget=1, budget_action="block"))
    net.request("GET", "https://capped.example/a")
    with pytest.raises(net.BudgetExceeded):
        net.request("GET", "https://capped.example/a")
    assert len(env["sent"]) == 1


def test_offline_raises_before_any_socket(env, monkeypatch):
    def fail(*a, **k):
        raise AssertionError("socket reached")

    monkeypatch.setattr(net, "_send", fail)
    monkeypatch.setenv(net.OFFLINE_ENV, "1")
    with pytest.raises(net.NetworkDisabled) as ei:
        net.request("GET", "https://example.org/x")
    assert "example.org" in str(ei.value) and net.OFFLINE_ENV in str(ei.value)
    assert isinstance(ei.value, RuntimeError)


def test_check_respects_offline_and_counts(env, monkeypatch):
    net.check("https://example.org/x")
    assert net.counters() == {"example.org": 1}
    monkeypatch.setenv(net.OFFLINE_ENV, "1")
    with pytest.raises(net.NetworkDisabled):
        net.check("https://example.org/x")


def test_session_applies_policy(env):
    s = net.session("nominatim.openstreetmap.org")
    s.get("https://nominatim.openstreetmap.org/a")
    s.get("https://nominatim.openstreetmap.org/b")
    assert env["sleeps"] == [1.0]
