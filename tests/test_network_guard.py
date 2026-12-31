"""The default test run has no network (tests/conftest.py::_block_network)."""

import socket

import pytest


@pytest.fixture
def _expect_blocked():
    """These tests block on purpose: reset the per-test count that conftest turns into a warning."""
    yield
    net = socket.socket.connect.__globals__["_NET"]
    net["blocked"] = 0
    net["by_origin"].clear()


@pytest.mark.usefixtures("_expect_blocked")
def test_outbound_connection_is_blocked():
    # Matched by message: pytest imports conftest as its own module, so the
    # NetworkBlocked class there is not tests.conftest.NetworkBlocked.
    with socket.socket() as s, pytest.raises(OSError, match="network access"):
        s.connect(("93.184.216.34", 80))


@pytest.mark.usefixtures("_expect_blocked")
def test_requests_get_is_blocked():
    import requests

    with pytest.raises(requests.exceptions.ConnectionError):
        requests.get("https://example.com", timeout=5)


def test_loopback_is_allowed():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        with socket.socket() as c:
            c.connect(srv.getsockname())


def test_connect_between_tests_is_blocked():
    """A job that outlives its test connects outside any test's window: still blocked."""
    state = socket.socket.connect.__globals__["_NET"]  # conftest's own module, not a re-import
    saved = dict(state)
    state.update(allowed=False, current=None, last="tests/test_x.py::test_leaker")
    try:
        with socket.socket() as s, pytest.raises(OSError, match=r"outside any test \(after tests/test_x"):
            s.connect(("93.184.216.34", 80))
    finally:
        state.update(saved)


def test_guard_is_installed_for_the_whole_session():
    """The patch is not undone at a test's teardown, only the allow-window closes."""
    assert socket.socket.connect.__name__ == "connect"
    assert "_NET" in socket.socket.connect.__globals__


def test_a_thread_is_blamed_on_the_test_that_started_it():
    """A thread connecting after its test ended is attributed to the test that started it."""
    import threading

    net = socket.socket.connect.__globals__["_NET"]
    seen = {}

    def worker():
        seen["origin"] = threading.current_thread()._origin_test
        try:
            with socket.socket() as s:
                s.connect(("93.184.216.34", 80))
        except OSError as exc:
            seen["msg"] = str(exc)

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert seen["origin"] == net["current"]
    assert net["current"] in seen["msg"]
    net["by_origin"].clear()
    net["blocked"] = 0
