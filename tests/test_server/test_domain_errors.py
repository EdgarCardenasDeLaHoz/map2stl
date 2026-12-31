"""app/server/core domain errors join the Map2stlError hierarchy with explicit statuses (F-ERRORS 3)."""
import importlib

import pytest

from geo2stl.errors import Map2stlError

M = "app.server.core."
#: (module, class, old base, status)
CASES = [
    ("dem.dem_store", "DemGone", LookupError, 410),
    ("jobs", "JobCancelled", Exception, 499),
    ("city.city_data", "CityAreaTooLarge", ValueError, 413),
    ("registration.mesh_import", "MeshImportError", ValueError, 400),
    ("registration.mesh_import", "UploadTooLarge", ValueError, 413),
    ("registration.photo_solve", "UnknownRegion", LookupError, 404),
    ("export.slicer", "SlicerError", RuntimeError, 503),
    ("export.cura_settings", "FormulaError", Exception, 400),
    ("dem.tile_store", "ConfigUnreadableError", RuntimeError, 503),
    ("city.benchmark_scores", "NeedsPaidFetches", Exception, 400),
    ("city.skyline_runs", "RunCancelled", Exception, 499),
]


@pytest.mark.parametrize(("mod", "name", "old", "status"), CASES, ids=[c[1] for c in CASES])
def test_class(mod, name, old, status):
    cls = getattr(importlib.import_module(M + mod), name)
    assert issubclass(cls, old) and issubclass(cls, Map2stlError)
    assert cls.http_status == status and "http_status" in vars(cls)
