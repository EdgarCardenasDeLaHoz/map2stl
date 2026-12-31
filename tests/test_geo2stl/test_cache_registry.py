"""The cache registry: every namespace written in the source is declared, once."""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

from geo2stl import cache as gc
from geo2stl import cache_registry as reg

ROOT = Path(__file__).resolve().parents[2]
_WRITERS = {"write_array_cache", "write_json_cache", "read_array_cache", "read_json_cache",
            "assert_declared"}
_SOURCE_DIRS = ("app", "city2stl", "geo2stl")


def _module_constants(tree: ast.Module) -> dict[str, str]:
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


@functools.cache
def _all_constants() -> dict[str, str]:
    """Namespace-looking module constants across the source (for names imported elsewhere)."""
    out: dict[str, str] = {}
    for d in _SOURCE_DIRS:
        for path in (ROOT / d).rglob("*.py"):
            for k, v in _module_constants(ast.parse(path.read_text(encoding="utf-8"))).items():
                if k.endswith(("NAMESPACE", "_NS")) or k.startswith("NS_"):
                    out.setdefault(k, v)
    return out


def _first_arg_namespaces(path: Path):
    """Yield (call_name, namespace-or-None, lineno) for cache calls in *path*."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    consts = {**_all_constants(), **_module_constants(tree)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        fn = node.func
        name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
        if name not in _WRITERS:
            continue
        a = node.args[0]
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            yield name, a.value, node.lineno
        elif isinstance(a, ast.Name):
            yield name, consts.get(a.id), node.lineno
        else:
            yield name, None, node.lineno


def test_no_duplicate_names():
    names = [c.name for c in reg.CACHES]
    assert len(names) == len(set(names))


def test_every_namespace_in_source_is_declared():
    missing, unresolved = [], []
    for d in _SOURCE_DIRS:
        for path in (ROOT / d).rglob("*.py"):
            if path.name == "cache_registry.py":
                continue
            for name, ns, line in _first_arg_namespaces(path):
                rel = f"{path.relative_to(ROOT)}:{line}"
                if ns is None:
                    unresolved.append((rel, name))      # variable namespace: checked below
                elif reg.spec_for(ns) is None:
                    missing.append((rel, ns))
    assert not missing, f"undeclared cache namespaces: {missing}"
    # A variable namespace is allowed only in helpers that take it as a parameter.
    allowed = ("providers/_survey.py", "providers/_cache.py", "model_cache.py",
               "app/server/core/storage/cache.py", "geo2stl/cache.py", "city2stl/height/providers")
    stray = [u for u in unresolved if not any(a in u[0].replace("\\", "/") for a in allowed)]
    assert not stray, f"cache calls with an unresolvable namespace: {stray}"


def test_survey_family_resolves_to_wildcard():
    for ns in ("survey_cnig_mdsn", "survey_cuzk_dmp_v2", "survey_ign_lidarhd",
               "survey_rediam_mdhn", "survey_usgs_3dep_copc"):
        assert reg.spec_for(ns).name == "survey_*"
        assert reg.spec_for(ns).ttl_s == 180 * 86400
    ept = reg.spec_for("survey_usgs_3dep_ept_CA_Sample_2020")
    assert ept.name == "survey_usgs_3dep_ept_*"


def test_wildcard_does_not_match_other_words():
    assert reg.spec_for("surveyor") is None
    assert reg.spec_for("dem_handles") is None
    assert reg.spec_for("dem").name == "dem"


def test_survey_ttl_applies_without_importing_a_provider():
    # _is_stale falls back to the family row, so a fresh process sees the 180 d TTL.
    import time
    assert not gc._is_stale(time.time() - 100 * 86400, "survey_cnig_mdsn")
    assert gc._is_stale(time.time() - 200 * 86400, "survey_cnig_mdsn")


def test_namespace_ttl_view_holds_only_pruned_concrete_rows():
    for ns, ttl in gc.NAMESPACE_TTL.items():
        spec = reg.spec_for(ns)
        assert spec.prune in (reg.TTL_CAP, reg.TTL_ONLY) and ttl == spec.ttl_s
    for spec in reg.CACHES:
        if spec.prune in (reg.MANUAL, reg.ON_WRITE):
            assert spec.name not in gc.NAMESPACE_TTL
    assert gc.NAMESPACE_TTL["dem_handle"] == 7 * 86400
    assert reg.spec_for("dem_handle").max_entries is None


def test_assert_declared():
    assert reg.assert_declared("dem") == "dem"
    with pytest.raises(KeyError):
        reg.assert_declared("nope_not_a_cache")


def test_decided_never_rows_have_policy():
    for ns in ("esa_lc", "hydro_orders", "borders", "river_carve", "mesh_import"):
        s = reg.spec_for(ns)
        assert (s.ttl_s, s.max_entries, s.prune) == (30 * 86400, 200, reg.TTL_CAP)
    for ns in ("osm_raster", "ndsm_ept"):
        assert reg.spec_for(ns).ttl_s == 90 * 86400
    for ns in ("tiles", "roof_tiles", "height_tiles", "roof_shapes.sqlite", "natural_earth",
               "hydrorivers"):
        assert reg.spec_for(ns).prune == reg.MANUAL


def test_registry_module_is_dependency_free():
    tree = ast.parse((ROOT / "geo2stl" / "cache_registry.py").read_text(encoding="utf-8"))
    mods = {n.module if isinstance(n, ast.ImportFrom) else a.name
            for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
            for a in (n.names if isinstance(n, ast.Import) else [n])}
    assert mods <= {"__future__", "dataclasses"}, mods
