"""Every on-disk cache follows geo2stl.cache.CACHE_ROOT (MAP2STL_CACHE), not the checkout.

HydroRIVERS, Natural Earth and the height tiles used to be built from the module's own
path, so a checkout pointed at a shared cache (a worktree, or a cache moved out of
OneDrive) silently re-downloaded them into <checkout>/cache.
"""
from pathlib import Path

from geo2stl import borders, hydrology
from geo2stl import cache as gc


def test_hydrorivers_and_natural_earth_follow_the_cache_root(tmp_path, monkeypatch):
    monkeypatch.setattr(gc, "CACHE_ROOT", str(tmp_path))     # one test elsewhere sets a str
    assert hydrology._cache_dir() == tmp_path / "hydrorivers"
    assert (tmp_path / "hydrorivers").is_dir()
    assert borders._cache_dir() == tmp_path / "natural_earth"


def test_no_module_builds_a_cache_path_from_its_own_location():
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for sub in ("geo2stl", "app", "city2stl/photo_label", "tools/photo_label"):
        for f in (root / sub).rglob("*.py"):
            text = f.read_text(encoding="utf-8", errors="replace")
            for needle in ('_MAP2STL_ROOT / "cache"', '_MAP2STL_ROOT) / "cache"',
                           'project_root / "cache"', 'REPO_ROOT / "cache"'):
                if needle in text:
                    offenders.append(f"{f.relative_to(root)}: {needle}")
    assert offenders == []
