"""Repo-wide import rules (F-IMPORTS step 2a)."""

import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

OWN_PACKAGES = ("app", "city2stl", "geo2stl", "skyline", "photo_label", "tools")
FIRST_PARTY = OWN_PACKAGES + ("numpy2stl",)
# skyline files are not checked as importers (F-IMPORTS Evidence: "skyline as importer excluded").
SKIP_IMPORTERS = ("skyline",)

# Shrink-only: (importer, owner module, private name) rows still owed a public name.
# numpy2stl rows go in step 3/4 (its own repo first).
ALLOWED = {
    # numpy2stl (steps 3 and 4)
    ("city2stl/registration/align_edit.py", "numpy2stl.registration.align.metrics", "_tolerant_iou"),
    ("city2stl/registration/scripts/robustness_test.py", "numpy2stl.registration.align", "_decompose_matrix"),
    ("geo2stl/hydrology.py", "numpy2stl.raster.burn", "_as_geojson_pairs"),
    ("tools/align_tool/export_align_data.py", "numpy2stl.raster.segment", "_adaptive_residual_threshold"),
    ("tools/align_tool/locate_buildings.py", "numpy2stl.raster.segment", "_adaptive_residual_threshold"),
}


def _is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _package_dirs() -> dict[str, Path]:
    dirs = {name: ROOT / name for name in OWN_PACKAGES}
    spec = importlib.util.find_spec("numpy2stl")
    if spec and spec.submodule_search_locations:
        dirs["numpy2stl"] = Path(next(iter(spec.submodule_search_locations)))
    return dirs


def _is_module(dirs: dict[str, Path], dotted: str) -> bool:
    root, *rest = dotted.split(".")
    base = dirs.get(root)
    if base is None:
        return False
    path = base.joinpath(*rest)
    return (path.is_dir() and (path / "__init__.py").exists()) or path.with_suffix(".py").exists() or not rest


def _violations(path: Path, importer: str, dirs: dict[str, Path]) -> set[tuple[str, str, str]]:
    tree = ast.parse(path.read_bytes())
    top = importer.split("/")[0]
    found: set[tuple[str, str, str]] = set()
    aliases: dict[str, str] = {}  # local name -> dotted first-party module

    def foreign(mod: str) -> bool:
        return mod.split(".")[0] in FIRST_PARTY and mod.split(".")[0] != top

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and foreign(node.module):
            for a in node.names:
                if _is_private(a.name):
                    found.add((importer, node.module, a.name))
                elif _is_module(dirs, f"{node.module}.{a.name}"):
                    aliases[a.asname or a.name] = f"{node.module}.{a.name}"
        elif isinstance(node, ast.Import):
            for a in node.names:
                if foreign(a.name) and a.asname:
                    aliases[a.asname] = a.name
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _is_private(node.attr) and isinstance(node.value, ast.Name):
            if node.value.id in aliases:
                found.add((importer, aliases[node.value.id], node.attr))
    return found


def test_no_cross_package_private_imports():
    dirs = _package_dirs()
    found: set[tuple[str, str, str]] = set()
    for pkg in OWN_PACKAGES:
        if pkg in SKIP_IMPORTERS:
            continue
        for path in sorted((ROOT / pkg).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            found |= _violations(path, rel, dirs)
    new = sorted(found - ALLOWED)
    assert not new, "cross-package private imports (rename to public at the owner):\n" + "\n".join(
        f"  {imp}: {mod}.{name}" for imp, mod, name in new)
    stale = sorted(ALLOWED - found)
    assert not stale, "ALLOWED rows no longer needed (remove them):\n" + "\n".join(
        f"  {imp}: {mod}.{name}" for imp, mod, name in stale)
