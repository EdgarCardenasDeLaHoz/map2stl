"""Prune and region clear read the cache registry (F-CACHEREG steps 3-4)."""
import json
import os
import time

import pytest

import geo2stl.cache as gc
from app.server.core.storage import cache as app_cache
from geo2stl.cache_registry import CACHES, spec_for


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(gc, "CACHE_ROOT", tmp_path)
    return tmp_path


def _entry(d, key, age_s=0.0, meta=None):
    d.mkdir(parents=True, exist_ok=True)
    npz, js = d / f"{key}.npz", d / f"{key}.json"
    npz.write_bytes(b"x" * 10)
    js.write_text(json.dumps(meta or {"_cached_at": time.time()}))
    t = time.time() - age_s
    for f in (npz, js):
        os.utime(f, (t, t))
    return npz, js


def test_wildcard_namespace_uses_family_ttl_and_is_pruned_without_provider_import(root):
    spec = spec_for("survey_cnig_mdsn")
    old = _entry(root / "survey_cnig_mdsn", "old", spec.ttl_s + 86400)
    new = _entry(root / "survey_cnig_mdsn", "new", 8 * 86400)   # past the old 7-day fallback
    assert app_cache.prune_cache("survey_cnig_mdsn") == 2
    assert not old[0].exists() and new[0].exists()
    res = app_cache.prune_all_caches()
    assert res["survey_cnig_mdsn"] == 0


def test_prune_all_expands_families_and_skips_other_rows(root):
    spec = spec_for("survey_usgs_3dep_ept_proj")
    old = _entry(root / "survey_usgs_3dep_ept_proj", "o", spec.ttl_s + 86400)
    assert app_cache.prune_all_caches()["survey_usgs_3dep_ept_proj"] == 2
    assert not old[0].exists()


def test_manual_rows_reported_with_size_in_dry_run_and_never_deleted(root):
    tiles = root / "tiles" / "osm"
    tiles.mkdir(parents=True)
    f = tiles / "a.jpg"
    f.write_bytes(b"x" * 100)
    os.utime(f, (1, 1))
    dry = app_cache.prune_all_caches(dry_run=True)
    assert dry["tiles"]["bytes"] == 100 and dry["tiles"]["policy"] == "manual"
    assert {c.name for c in CACHES if not c.is_family and c.name != "library_sessions"} <= set(dry)
    assert app_cache.prune_all_caches()["tiles"] == 0
    assert f.exists()


def test_uncapped_specs_keep_every_entry(root):
    for i in range(205):
        _entry(root / "dem_handle", f"h{i}")
    assert app_cache.prune_cache("dem_handle") == 0
    for i in range(205):
        _entry(root / "dem", f"d{i}")
    assert app_cache.prune_cache("dem") == 2 * 5


def _wsen(root, ns, key, box):
    return _entry(root / ns, key, meta={"bbox": box, "_cached_at": time.time()})


def test_region_clear_reads_wsen_list_and_skips_zero_box(root):
    inside = _wsen(root, "dem", "in", [0.0, 0.0, 1.0, 1.0])
    outside = _wsen(root, "dem", "out", [10.0, 10.0, 11.0, 11.0])
    zero = _wsen(root, "dem", "zero", [0.0, 0.0, 0.0, 0.0])
    handle = _wsen(root, "dem_handle", "h", [0.0, 0.0, 1.0, 1.0])
    out = app_cache.clear_bbox_cache(2, -1, 2, -1)
    assert out["deleted"] == {"dem": 2}
    assert out["skipped_no_bbox"] == {"dem": 2}
    assert not inside[0].exists()
    assert outside[0].exists() and zero[0].exists() and handle[0].exists()
