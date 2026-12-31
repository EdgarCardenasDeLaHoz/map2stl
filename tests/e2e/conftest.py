"""E2E test fixtures: live server + console-error gate.

Starts uvicorn once per test session, exposes the URL as `live_server_url`,
and wraps `page` with a strict console-error / page-error gate so any test
that triggers a JS error or unhandled promise rejection fails automatically.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def pytest_addoption(parser) -> None:
    parser.addoption("--update-baselines", action="store_true", default=False,
                     help="Write the screenshots in tests/e2e/__screenshots__ instead of comparing to them.")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# Regions every e2e server starts with, so the suite never depends on the user's own data.db.
# Boxes are 0.5 deg (~50 km, over the 25 km "city" diagonal, so the Extrude tab offers the plain
# STL/3MF/OBJ formats) with different bboxes. TOWN_REGION is a ~5 km box: a city-sized region.
SEED_REGIONS: list[dict] = [
    {"name": f"E2E Region {i:02d}", "label": "E2E",
     "north": 40.0 + i * 1.0 + 0.5, "south": 40.0 + i * 1.0,
     "east": -105.0 + i * 1.0 + 0.5, "west": -105.0 + i * 1.0}
    for i in range(16)
]
TOWN_REGION: dict = {"name": "ZZ E2E Town", "label": "E2E",
                     "north": 40.05, "south": 40.0, "east": -104.95, "west": -105.0}
SEED_REGIONS.append(TOWN_REGION)


def _seed_regions(url: str) -> None:
    """Create SEED_REGIONS through the app's own API."""
    for region in SEED_REGIONS:
        req = Request(f"{url}/api/regions", data=json.dumps(region).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
        urlopen(req, timeout=30).read()


def _run_uvicorn(*, test_mode: bool) -> Iterator[str]:
    """Start `app.server.server:app` on a free port, yield its URL, then stop it.

    When *test_mode* is True the server runs with MAP2STL_TEST_MODE=1, so the DEM
    endpoint returns a fast deterministic gradient with no Earth Engine / network I/O
    (see app/server/routers/terrain.py).

    Each session gets its own MAP2STL_CACHE directory (a fresh tempdir), so a
    stale/flat entry from a real (non-test) DEM fetch in the shared repo cache
    can never leak into a test run and cause a false "DEM has no elevation
    data" preview failure — this bit an earlier version of the export-pipeline
    e2e tests via a poisoned cache entry left over from manual testing.
    """
    port = _free_port()
    env = dict(os.environ)
    if test_mode:
        env["MAP2STL_TEST_MODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="map2stl_e2e_cache_", ignore_cleanup_errors=True) as cache_dir:
        env["MAP2STL_CACHE"] = cache_dir
        # A throwaway database per server session (hermetic: never the checkout's data.db).
        env["MAP2STL_DB_PATH"] = str(Path(cache_dir) / "e2e_data.db")
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.server.server:app",
             "--port", str(port), "--host", "127.0.0.1"],
            cwd=REPO_ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        url = f"http://127.0.0.1:{port}"
        # A cold CI runner can take well over a second to answer the first request, and a
        # read that times out raises TimeoutError, not URLError: retry on both.
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                urlopen(f"{url}/api/regions", timeout=5)
                break
            except (URLError, TimeoutError, ConnectionError):
                time.sleep(0.5)
        else:
            proc.terminate()
            raise RuntimeError("uvicorn did not become ready in 90s")

        try:
            _seed_regions(url)
            yield url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


@pytest.fixture(scope="session")
def live_server_url() -> Iterator[str]:
    """Live server (normal mode) for load/contract/interaction smoke tests."""
    yield from _run_uvicorn(test_mode=False)


@pytest.fixture(scope="session")
def live_server_url_testmode() -> Iterator[str]:
    """Live server with MAP2STL_TEST_MODE=1 — deterministic DEM, no network.

    Used by data-flow tests (e.g. terrain fetch) that must run reliably offline.
    """
    yield from _run_uvicorn(test_mode=True)


@pytest.fixture
def strict_page(page):
    """A `page` with a console-error / page-error gate.

    Errors that match `_IGNORED_PATTERNS` are filtered (third-party noise);
    everything else fails the test at teardown.
    """
    errors: list[str] = []
    page_errors: list[str] = []

    def _on_console(msg):
        if msg.type == "error":
            text = msg.text
            if not any(p in text for p in _IGNORED_PATTERNS):
                errors.append(text)

    def _on_page_error(exc):
        page_errors.append(str(exc))

    bad_responses: list[str] = []
    page.on("console", _on_console)
    page.on("pageerror", _on_page_error)
    # The console line for a failed fetch has no URL; keep them to name it in the failure.
    page.on("requestfailed", lambda r: bad_responses.append(f"FAILED {r.method} {r.url} ({r.failure})"))
    page.on("response", lambda r: bad_responses.append(f"{r.status} {r.request.method} {r.url}") if r.status >= 400 else None)

    yield page

    failures = []
    if errors:
        failures.append("console errors:\n  - " + "\n  - ".join(errors))
        if bad_responses:
            failures.append("failed responses:\n  - " + "\n  - ".join(bad_responses))
    if page_errors:
        failures.append("page errors:\n  - " + "\n  - ".join(page_errors))
    if failures:
        pytest.fail("\n\n".join(failures))


# Add patterns here only for known-noisy third-party warnings, not real bugs.
_IGNORED_PATTERNS: tuple[str, ...] = (
    # Leaflet logs a 404 for the default marker icon when served via custom
    # static handler; not relevant to app correctness.
    "marker-icon",
)


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict, browser_type) -> dict:
    """Render WebGL on the GPU (D3D11 via ANGLE); without it Chromium falls back to swiftshader on the CPU.

    When Playwright's own Chromium build for this version is not downloaded (e.g. only a
    newer build sits in ms-playwright), use the installed Edge instead of erroring every test;
    ``--browser-channel`` on the command line still wins.
    """
    # A CI runner has no GPU, so D3D11 cannot create a WebGL context and the 3D viewer logs a
    # console error that fails the test; there, render WebGL in software (SwiftShader) instead.
    gl = (["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
          if os.environ.get("GITHUB_ACTIONS") == "true" else ["--use-angle=d3d11"])
    args = {**browser_type_launch_args,
            "args": [*browser_type_launch_args.get("args", []), *gl]}
    if (browser_type.name == "chromium" and "channel" not in args
            and not Path(browser_type.executable_path).exists()):
        args["channel"] = "msedge"
    return args


@pytest.fixture(autouse=True)
def _settle_downloads(context) -> Iterator:
    """Let every download a test started finish before its context closes.

    Each model export also downloads a recipe ``.json`` sidecar right after the model file.
    A test that waits only for the model ends while the sidecar is still in progress;
    closing the context then cancels it, and Edge crashes on that cancel (exit 0xC0000005),
    taking the shared session browser and every later test with it.
    """
    downloads = []
    context.on("page", lambda p: p.on("download", lambda d: downloads.append(d)))
    yield
    for d in downloads:
        try:
            d.path()  # blocks until the download has finished
        except Exception:  # failed or cancelled: nothing left in flight
            pass


# 1x1 transparent PNG, served for every third-party map tile.
_BLANK_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
_TILE_HOSTS = ("tile.openstreetmap.org", "basemaps.cartocdn.com", "arcgisonline.com",
               "tile.opentopomap.org", "stadiamaps.com")


@pytest.fixture(autouse=True)
def _offline_map_tiles(context) -> None:
    """Serve a blank tile for third-party basemaps. A page that waits on a tile server that
    is slow or unreachable logs ``net::ERR_CONNECTION_TIMED_OUT`` to the console, which the
    strict gate turns into a failure unrelated to the app."""
    context.route(
        lambda url: any(h in url for h in _TILE_HOSTS),
        lambda route: route.fulfill(status=200, content_type="image/png", body=_BLANK_PNG))


@pytest.fixture(autouse=True)
def _no_keys_dialog(context) -> None:
    """MainHeader.vue shows a slim "not set up" banner under the header when a key is missing;
    it would push the page down. Mark it as dismissed for this browser session."""
    context.add_init_script("try { sessionStorage.setItem('map2stl_keysBannerDismissed', '1'); } catch (e) {}")
