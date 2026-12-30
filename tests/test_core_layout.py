"""Layout guards for ``app/server/core`` (F-CORESPLIT)."""

import ast
import importlib
import pkgutil
from pathlib import Path

import app.server.core as core_pkg

CORE = Path(__file__).resolve().parents[1] / "app" / "server" / "core"

#: Shared infrastructure that stays at the root of core/ for good.
ROOT_MODULES = {"jobs", "inflight", "validation", "responses", "onedrive_check", "defaults"}

#: Flat modules still waiting to move into a subpackage. Each F-CORESPLIT step removes its
#: modules from this set; the test fails if a module appears or leaves without the set changing.
PENDING_MOVE = {
    "city_data", "city_fetch_tasks", "landmarks", "skyline_runs", "benchmark_scores",  # city/
    "export", "export_params", "export_tasks", "preflight", "puzzle", "cut", "recipe",
    "slicer", "cura_settings", "frame_params", "city_model_task", "terrain_height",    # export/
    "db", "cache", "region_tags", "printed_models",                                    # storage/
}


def test_every_core_module_imports():
    """A top-level import cycle anywhere under core/ fails here, at import time."""
    names = [m.name for m in pkgutil.walk_packages(core_pkg.__path__, "app.server.core.")]
    assert names
    for name in names:
        importlib.import_module(name)


def test_flat_modules_are_the_root_list_plus_pending():
    flat = {p.stem for p in CORE.glob("*.py") if p.stem != "__init__"}
    assert flat == ROOT_MODULES | PENDING_MOVE


def test_core_does_not_import_routers():
    """Core is below the routers: nothing under core/ imports ``app.server.routers``,
    at module level or inside a function."""
    offenders = []
    for path in sorted(CORE.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
                if node.module == "app.server":
                    names += [f"app.server.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            if any(n == "app.server.routers" or n.startswith("app.server.routers.") for n in names):
                offenders.append(f"{path.relative_to(CORE)}:{node.lineno}")
    assert not offenders, f"core imports routers: {offenders}"


def test_composite_sources_register_without_routers():
    """A non-server caller of export_params gets the osm_* composite sources: importing the
    core module alone registers them, and no router module is loaded."""
    import subprocess
    import sys

    code = (
        "import sys, app.server.core.dem.composite\n"
        "from geo2stl.dem import _LAYER_SOURCES\n"
        "names = {'osm_buildings', 'osm_roads', 'osm_waterways', 'osm_walls', 'hydrorivers', 'lakes'}\n"
        "missing = names - set(_LAYER_SOURCES)\n"
        "assert not missing, missing\n"
        "assert not [m for m in sys.modules if m.startswith('app.server.routers')]\n"
    )
    root = CORE.parents[2]
    done = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True,
                          text=True, timeout=120, env={**__import__("os").environ, "PYTHONPATH": str(root)})
    assert done.returncode == 0, done.stderr[-800:]
