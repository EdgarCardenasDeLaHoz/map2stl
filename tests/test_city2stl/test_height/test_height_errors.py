"""F-ERRORS step 9 (city2stl/height): narrowed handlers skip the expected faults and let others out."""

import json

import numpy as np
import pytest

from city2stl.height import infill, survey_fill
from city2stl.height.providers import google_3d


def test_infill_collinear_points_fall_back_to_nearest():
    hm = np.full((6, 6), np.nan, dtype=np.float32)
    hm[3, :4] = [5.0, 6.0, 7.0, 8.0]          # all known points on one line: no triangulation
    out = infill.infill_idw(hm)
    assert np.isfinite(out).all()


def test_default_polygons_skip_malformed_geometry_only(monkeypatch):
    feats = [{"properties": {"building": "yes", "height_source": "default"},
              "geometry": {"type": "Polygon", "coordinates": [[[0, 0]]]}}]
    assert survey_fill._default_polygons(feats) == {}      # malformed: skipped

    import shapely.geometry as sg

    def boom(_g):
        raise RuntimeError("not a geometry fault")
    monkeypatch.setattr(sg, "shape", boom)
    with pytest.raises(RuntimeError):
        survey_fill._default_polygons(feats)


def test_google_key_ignores_unreadable_config_but_not_other_faults(monkeypatch, tmp_path):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    from pathlib import Path
    real = Path.read_text

    def bad(self, *a, **k):
        if self.name == "config.json":
            return "{not json"
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "exists", lambda self: self.name == "config.json")
    monkeypatch.setattr(Path, "read_text", bad)
    assert google_3d.get_api_key() is None                # ValueError: skipped

    monkeypatch.setattr(json, "loads", lambda *_a: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        google_3d.get_api_key()
