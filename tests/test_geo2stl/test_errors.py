"""geo2stl domain errors share one hierarchy and each carries its own HTTP status (F-ERRORS)."""
import pytest

from geo2stl import copernicus_aws, errors, frame, hydrology, idee_mdt, net, osm, trails

#: (class, old base kept, expected status)
CASES = [
    (net.NetworkDisabled, RuntimeError, 503),
    (net.BudgetExceeded, RuntimeError, 503),
    (copernicus_aws.TooManyTiles, ValueError, 413),
    (frame.FrameError, ValueError, 400),
    (frame.AntimeridianError, ValueError, 400),
    (hydrology.HydroRiversUnavailable, RuntimeError, 503),
    (idee_mdt.OutsideCoverage, RuntimeError, 400),
    (osm.OverpassRemarkError, RuntimeError, 502),
    (trails.TrailsUpstreamError, RuntimeError, 502),
]


@pytest.mark.parametrize(("cls", "old_base", "status"), CASES, ids=lambda v: getattr(v, "__name__", v))
def test_class_keeps_old_base_and_gains_map2stl_error(cls, old_base, status):
    assert issubclass(cls, old_base)
    assert issubclass(cls, errors.Map2stlError)
    assert cls.http_status == status
    assert "http_status" in vars(cls), "http_status must be written on the class, not inherited"


def test_kind_statuses():
    assert {k.__name__: k.http_status for k in (
        errors.InputError, errors.NotFoundError, errors.GoneError, errors.TooLargeError,
        errors.UpstreamError, errors.UnavailableError, errors.CancelledByUser, errors.ConflictError)} == {
        "InputError": 400, "NotFoundError": 404, "GoneError": 410, "TooLargeError": 413,
        "UpstreamError": 502, "UnavailableError": 503, "CancelledByUser": 499, "ConflictError": 409}


def test_too_many_tiles_still_constructs():
    exc = copernicus_aws.TooManyTiles(30)
    assert exc.n_tiles == 30 and isinstance(exc, errors.TooLargeError)
