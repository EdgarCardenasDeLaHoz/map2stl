"""
Shared pytest fixtures for map2stl API tests.

Sets MAP2STL_TEST_MODE=1 so the DEM endpoint returns a fast deterministic
response without any Earth Engine or network calls.
"""
import os
import threading
import warnings
from pathlib import Path

import pytest

# One BLAS / OpenMP thread per test process, set before numpy loads (an explicit setting
# wins). openblas64 starts 12 threads per process, so 6 xdist workers ran 30-41 threads
# each on 12 hardware threads; the workers inherit this from the controlling process.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

# OneDrive conflict copies ("test_x-DESKTOP-K0K0EAO.py") are not test modules: the name is not
# importable, and a cloud-only copy cannot even be read while sync is paused, which turned into
# a collection error for the whole run.
collect_ignore_glob = ["*-DESKTOP-*", "*-LAPTOP-*"]

# Enable test mode before importing the app
os.environ["MAP2STL_TEST_MODE"] = "1"
# Scripts imported by tests call scratch_guard() at module level; its RAM/GPU waits held a
# test for 810 s inside the 6-worker suite (city2stl/resources.py::scratch_guard).
os.environ["MAP2STL_SKIP_RESOURCE_WAIT"] = "1"


@pytest.fixture()
def settings_override():
    """Force settings fields for the test, in both registries (F-CONFIG step 3).

    ``settings_override(offline=True, usage_log=False)``: library fields go to
    ``geo2stl.settings.override``, app fields to ``app.server.settings.override``; each call
    is undone at teardown. Import-time constants (``CACHE_ROOT``, ``DB_PATH``) do not move,
    and subprocess workers see ``os.environ``, not this override.
    """
    import contextlib

    from app.server import settings as app_settings

    with contextlib.ExitStack() as stack:
        def apply(**fields):
            stack.enter_context(app_settings.override(**fields))
        yield apply


def _seed_db(db_path: Path) -> None:
    """Initialise a fresh SQLite DB and insert the pre-existing TestRegion."""
    import app.server.core.storage.db as db_module
    db_module.init_db(db_path)
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(
        "INSERT OR REPLACE INTO regions "
        "(name, label, description, north, south, east, west, "
        " dim, depth_scale, water_scale, height, base, subtract_water, sat_scale) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("TestRegion", None, "Test region",
         40.0, 39.9, -75.1, -75.2,
         100, 0.5, 0.05, 10.0, 2.0, 1, 500),
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def tmp_data_dir(tmp_path, monkeypatch):
    """
    Redirect storage paths to a temporary directory so tests never touch
    real data files or the production SQLite database.

    - Points core.storage.db.DB_PATH to a fresh tmp SQLite file with TestRegion seeded.
    - Redirects CACHE_ROOT so cache reads/writes go to tmp/.

    IMPORTANT: imports use the same short paths that server.py uses
    (e.g. `import app.server.routers.regions`, not `map2stl.ui.routers.regions`)
    so monkeypatching hits the same module objects the app routes close over.
    """
    # Trigger the server import first so all modules are in sys.modules
    import app.server  # noqa: F401 — ensures routers are imported
    import app.server.core.storage.db as db_module
    import app.server.routers.cities as cities_router
    import geo2stl.cache as cache_module

    # Redirect SQLite to a fresh temp file with TestRegion pre-seeded
    test_db = tmp_path / "test_data.db"
    _seed_db(test_db)
    monkeypatch.setattr(db_module, "DB_PATH", test_db)

    # Redirect disk cache so tests never write to Code/cache/
    test_cache_root = tmp_path / "cache"
    test_cache_root.mkdir()
    monkeypatch.setattr(cache_module, "CACHE_ROOT", test_cache_root)
    # Also update the CACHE_ROOT reference already imported into the cities router
    monkeypatch.setattr(cities_router, "CACHE_ROOT", test_cache_root)
    # mesh_import binds its own CACHE_ROOT name (uploads go to CACHE_ROOT/mesh_imports);
    # without this, every client test that uploads a mesh (test_landmarks_api.py)
    # left a folder in the real cache/mesh_imports.
    import app.server.core.registration.mesh_import as mesh_import_module
    monkeypatch.setattr(mesh_import_module, "CACHE_ROOT", test_cache_root)

    return {
        "db_path": test_db,
        "cache_root": test_cache_root,
        "tmp_path": tmp_path,
    }


@pytest.fixture()
def client(tmp_data_dir):
    """FastAPI TestClient using the real server app with patched paths."""
    from fastapi.testclient import TestClient

    from app.server.server import app
    return TestClient(app)


class NetworkBlocked(OSError):
    """Raised for an outbound connection from a test not marked ``integration``."""


def _proxy_addresses() -> set[tuple[str, int]]:
    """(host, port) of every configured HTTP(S) proxy. In a cloud session the
    proxy listens on 127.0.0.1, so "loopback is local" alone would let traffic out."""
    from urllib.parse import urlsplit

    out = set()
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        url = os.environ.get(var)
        if url:
            parts = urlsplit(url)
            if parts.hostname and parts.port:
                out.add((parts.hostname, parts.port))
    return out


#: State of the network guard. ``allowed`` is True only inside a test marked ``integration`` or
#: ``requires_network``; ``current`` is the nodeid of the running test (None between tests).
_NET = {"allowed": False, "current": None, "last": None, "proxies": set(), "blocked": 0,
        "by_origin": {}}



def _check_address(sock, address):
    import socket

    if _NET["allowed"]:
        return
    if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
        host, port = address[0], address[1]
        local = host in ("127.0.0.1", "::1", "localhost")
        if not local or (host, port) in _NET["proxies"]:
            _NET["blocked"] += 1
            # A thread belongs to the test that started it (``Thread.start`` hook below), however
            # late it connects; a leaked thread is blamed on its own test, not on the running one.
            origin = getattr(threading.current_thread(), "_origin_test", None) or _NET["current"]
            if origin:
                _NET["by_origin"][origin] = _NET["by_origin"].get(origin, 0) + 1
            where = (origin or f"outside any test (after {_NET['last']})")
            if origin and origin != _NET["current"]:
                where += f" (leaked thread, running during {_NET['current'] or 'no test'})"
            raise NetworkBlocked(
                f"network access to {host}:{port} in {where} (thread {threading.current_thread().name}); "
                "stub it, join the job before the test ends, or mark the test @pytest.mark.requires_network")


@pytest.fixture(autouse=True, scope="session")
def _network_guard_session():
    """Block outbound connections for the whole session, not only inside a test.

    A job a test starts and does not join (a registration job, an export warm-up) can outlive
    the test and fetch terrain after teardown; a per-test patch would already be lifted by then
    (a live OpenTopography call from the pre-push run, 2026-12-31). The guard lifts only
    inside tests marked ``integration`` or ``requires_network`` (see ``_block_network``).
    """
    import socket

    _NET["proxies"] = _proxy_addresses()
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_start = threading.Thread.start

    def start(thread, *a, **k):
        thread._origin_test = (getattr(threading.current_thread(), "_origin_test", None)
                               or _NET["current"])
        return real_start(thread, *a, **k)

    threading.Thread.start = start

    def connect(sock, address):
        _check_address(sock, address)
        return real_connect(sock, address)

    def connect_ex(sock, address):
        _check_address(sock, address)
        return real_connect_ex(sock, address)

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex = real_connect, real_connect_ex
        threading.Thread.start = real_start
        if _NET["by_origin"]:
            import sys
            sys.stderr.write("\nblocked network connects by originating test: "
                             + ", ".join(f"{n} {t}" for t, n in sorted(_NET["by_origin"].items())) + "\n")


@pytest.fixture(autouse=True)
def _block_network(request, _network_guard_session):
    """No outbound connections unless the test is marked ``integration`` or
    ``requires_network`` (those are skipped offline, see ``pytest_collection_modifyitems``).

    The default run must not depend on the internet: two skyline report tests
    used to fetch 192 live ESRI tiles (~50 s; audit 2026-10-05). Loopback
    stays allowed (live-server tests), except a proxy listening there. The patch itself is
    session-wide (``_network_guard_session``); this fixture only opens the window for a
    marked test and records which test is running.
    """
    marked = bool(request.node.get_closest_marker("integration")
                  or request.node.get_closest_marker("requires_network"))
    proxy_vars = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY")
    saved_env = {} if marked else {v: os.environ.pop(v) for v in proxy_vars if v in os.environ}
    _NET["allowed"], _NET["current"], _NET["blocked"] = marked, request.node.nodeid, 0
    try:
        yield
    finally:
        own = _NET["by_origin"].get(request.node.nodeid, 0)
        if own:
            # A warning, not a failure: it shows in the summary, also under xdist.
            warnings.warn(f"{own} blocked network connects in {request.node.nodeid}: "
                          "stub the fetch", stacklevel=1)
        _NET["allowed"], _NET["current"], _NET["last"] = False, None, request.node.nodeid
        os.environ.update(saved_env)


@pytest.fixture(autouse=True)
def _isolate_export_tasks():
    """Drain export threads started by a test and restore the task registry.

    ``start_export_task`` runs each job in a daemon thread named
    ``export-<task_id>`` and records it in ``export_tasks._export_tasks``.
    Tests that start exports without polling to completion would otherwise
    leak running threads (and registry entries) into later tests.
    """
    import sys
    import threading
    import time

    mod = sys.modules.get("app.server.core.export.export_tasks")
    before_threads = set(threading.enumerate())
    before_tasks = dict(getattr(mod, "_export_tasks", {}) or {}) if mod else None

    yield

    new_exports = [
        t for t in threading.enumerate()
        if t not in before_threads and t.name.startswith("export-")
    ]
    deadline = time.monotonic() + 10.0
    for t in new_exports:
        t.join(timeout=max(0.0, deadline - time.monotonic()))

    mod = sys.modules.get("app.server.core.export.export_tasks")
    tasks = getattr(mod, "_export_tasks", None) if mod else None
    if tasks is None:
        return
    lock = getattr(mod, "_export_tasks_lock", None)
    if lock is None:
        import contextlib
        lock = contextlib.nullcontext()
    with lock:
        leaked = [tid for tid in tasks if not before_tasks or tid not in before_tasks]
        removed = [tasks.pop(tid) for tid in leaked]
    for task in removed:
        path = getattr(task, "result_path", None)
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass


@pytest.fixture(autouse=True)
def _isolate_disk_cache(request, tmp_path):
    """Every test gets an empty disk cache (``geo2stl.cache.CACHE_ROOT``).

    Library code now caches by default (trails, city-model layers and terrain), so
    a test that never asked for ``tmp_data_dir`` would otherwise read results a
    previous run left in ``Code/cache/`` and write its fakes there. Integration
    tests keep the real cache. ``tmp_data_dir`` (requested explicitly, so set up
    after this autouse fixture) redirects it again, to its own folder.

    Set and restored by hand, not with ``monkeypatch``: requesting it here would
    set it up before ``_isolate_export_tasks`` and so undo a test's patches only
    after that fixture's teardown ran with them (a patched ``time.monotonic``).
    """
    if request.node.get_closest_marker("integration"):
        yield
        return
    import geo2stl.cache as cache_module
    import geo2stl.dem as dem_module
    import geo2stl.water_layers as wl_module

    saved = cache_module.CACHE_ROOT
    cache_module.CACHE_ROOT = tmp_path / "_isolated_cache"
    # The in-memory layers over the disk cache go too, or a carve or shared base
    # memoised by one test answers the next test's (faked) request.
    wl_module._CARVE_MEMO.clear()
    dem_module._SHARED_BASE_MEMO.clear()
    yield
    cache_module.CACHE_ROOT = saved


@pytest.fixture(autouse=True)
def _no_live_height_enhancement(request, monkeypatch):
    """Keep POST /api/cities offline: height enhancement queries lidar and raster services,
    and the survey fill on read (``city_data.with_survey_heights``) queries survey lidar.

    Tests of the enhancement itself, and integration tests, get the real thing.
    """
    nodeid = request.node.nodeid
    if ("test_city_height_enhance" in nodeid or "test_survey_fill" in nodeid
            or request.node.get_closest_marker("integration")):
        return
    import app.server.core.city.city_data as city_data
    monkeypatch.setattr(city_data, "enhance_city_data", lambda result, *a, **k: result)
    monkeypatch.setattr(city_data, "with_survey_heights", lambda payload, *a, **k: payload)


# ---------------------------------------------------------------------------
# Local-only resources (cloud sessions, fresh clones): see .claude/hooks/session-start.sh.
# A test marked requires_cache / requires_gpu / requires_network / requires_keys is skipped,
# with the reason, when this machine lacks the resource; integration tests (live calls) also
# count as requires_network. The default run needs none of them.
# ---------------------------------------------------------------------------
_RESOURCES: dict = {}


def _have(resource: str) -> bool:
    if resource in _RESOURCES:
        return _RESOURCES[resource]
    ok = False
    if resource == "cache":
        root = Path(os.environ.get("MAP2STL_CACHE") or Path(__file__).resolve().parents[1] / "cache")
        ok = root.is_dir() and any(root.iterdir())
    elif resource == "gpu":
        try:
            import torch
            ok = bool(torch.cuda.is_available())
        except Exception:  # noqa: BLE001 - no torch or a broken CUDA install: no GPU
            ok = False
    elif resource == "network":
        import socket
        try:
            socket.create_connection(("1.1.1.1", 443), timeout=2).close()
            ok = True
        except OSError:
            ok = False
    elif resource == "keys":
        root = Path(__file__).resolve().parents[1]
        env = root / ".env"
        ok = bool(os.environ.get("GOOGLE_MAPS_API_KEY")
                  or (env.is_file() and "GOOGLE_MAPS_API_KEY" in env.read_text(errors="ignore"))
                  or (root / "config.json").is_file())
    _RESOURCES[resource] = ok
    return ok


def pytest_collection_modifyitems(config, items):
    reasons = {"cache": "no local cache (cache/ or MAP2STL_CACHE)", "gpu": "no CUDA GPU",
               "network": "no network", "keys": "no API keys (.env / config.json)"}
    for item in items:
        need = {m.name.removeprefix("requires_") for m in item.iter_markers()
                if m.name.startswith("requires_")}
        if item.get_closest_marker("integration"):
            need.add("network")
        for r in sorted(need):
            if r in reasons and not _have(r):
                item.add_marker(pytest.mark.skip(reason=reasons[r]))
                break


@pytest.fixture(autouse=True)
def _isolate_google_usage(request, tmp_path, monkeypatch):
    """The paid-request counter writes to a per-test file, never ``output/usage``."""
    if request.node.get_closest_marker("integration"):
        return
    monkeypatch.setenv("MAP2STL_GOOGLE_USAGE_FILE", str(tmp_path / "_google_usage.json"))


@pytest.fixture(autouse=True)
def _isolate_panorama_reports(request, tmp_path_factory, monkeypatch):
    """City reads apply Street View heights from the skyline reports and photo-solve readings
    on disk (``city2stl.panorama_heights``); in the worktree those are the real reports. Each
    test sees empty folders instead, so its city payload is the OSM data it set up."""
    if request.node.get_closest_marker("integration"):
        return
    # outside the test's own tmp_path, which some tests list
    reports = tmp_path_factory.mktemp("skyline_reports")
    photos = tmp_path_factory.mktemp("photo_heights")
    monkeypatch.setenv("MAP2STL_SKYLINE_REPORTS", str(reports))
    monkeypatch.setenv("MAP2STL_PHOTO_ANNOTATIONS_DIR", str(photos))

