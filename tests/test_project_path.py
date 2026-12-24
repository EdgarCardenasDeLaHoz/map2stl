"""``geo2stl.cache.project_path`` sends ``runs/...`` and ``cache/...`` to the configurable roots."""
from pathlib import Path

from geo2stl import cache


def test_runs_and_cache_follow_their_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "RUNS_ROOT", tmp_path / "r")
    monkeypatch.setattr(cache, "CACHE_ROOT", tmp_path / "c")
    assert cache.project_path("runs/photo/x.png") == tmp_path / "r" / "photo" / "x.png"
    assert cache.project_path("cache/opentopo/a.tif") == tmp_path / "c" / "opentopo" / "a.tif"
    assert cache.project_path("runs") == tmp_path / "r"


def test_other_paths_stay_relative_to_map2stl_and_absolute_ones_pass(tmp_path):
    assert cache.project_path("city2stl/x.json") == cache._MAP2STL_DIR / "city2stl" / "x.json"
    assert cache.project_path(tmp_path) == Path(tmp_path)


def test_env_moves_the_runs_root(tmp_path):
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "from geo2stl.cache import RUNS_ROOT; print(RUNS_ROOT)"],
                         env={**__import__("os").environ, "MAP2STL_RUNS": str(tmp_path)},
                         cwd=cache._MAP2STL_DIR, capture_output=True, text=True, check=True)
    assert Path(out.stdout.strip()) == tmp_path


def test_warn_if_synced_flags_onedrive_paths(capsys):
    from pathlib import Path

    from geo2stl.cache import warn_if_synced
    assert warn_if_synced(Path("C:/Users/x/OneDrive/Documents/map2stl/cache"), "cache", "MAP2STL_CACHE")
    assert "MAP2STL_CACHE" in capsys.readouterr().err
    assert not warn_if_synced(Path("C:/Users/x/data/map2stl/cache"), "cache", "MAP2STL_CACHE")


def test_unset_stores_default_to_the_local_data_folder_not_the_project():
    """With no MAP2STL_CACHE / MAP2STL_RUNS the roots are ~/data/map2stl/..., never in the checkout."""
    import subprocess
    import sys
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in ("MAP2STL_CACHE", "STRM2STL_CACHE", "MAP2STL_RUNS")}
    out = subprocess.run(
        [sys.executable, "-c", "from geo2stl.cache import CACHE_ROOT, RUNS_ROOT, DATA_HOME;"
         "print(CACHE_ROOT == DATA_HOME / 'map2stl' / 'cache', RUNS_ROOT == DATA_HOME / 'map2stl' / 'runs')"],
        cwd=cache._MAP2STL_DIR, env=env, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["True", "True"]
