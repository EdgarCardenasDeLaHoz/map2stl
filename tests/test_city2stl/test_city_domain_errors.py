"""city2stl domain errors join the Map2stlError hierarchy with explicit statuses (F-ERRORS 3)."""
import importlib

import pytest

from geo2stl.errors import Map2stlError

CASES = [
    ("city2stl.fetch", "FetchCancelled", RuntimeError, 499),
    ("city2stl.fetch", "OverpassUpstreamError", RuntimeError, 502),
    ("city2stl.landmarks", "LandmarkError", ValueError, 400),
    ("city2stl.height.providers._survey", "SurveyError", RuntimeError, 502),
    ("city2stl.height.satellite.geopose", "BackendUnavailable", RuntimeError, 503),
    ("city2stl.height.satellite.geopose", "GpuUnavailable", RuntimeError, 503),
]


@pytest.mark.parametrize(("mod", "name", "old", "status"), CASES, ids=[c[1] for c in CASES])
def test_class(mod, name, old, status):
    cls = getattr(importlib.import_module(mod), name)
    assert issubclass(cls, old) and issubclass(cls, Map2stlError)
    assert cls.http_status == status and "http_status" in vars(cls)
