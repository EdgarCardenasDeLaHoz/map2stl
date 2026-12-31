"""One handler maps every Map2stlError to its http_status with the shared body (F-ERRORS 4)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.server.core.errors import install_error_handlers
from geo2stl import errors

KINDS = [errors.InputError, errors.NotFoundError, errors.GoneError, errors.TooLargeError,
         errors.UpstreamError, errors.UnavailableError, errors.CancelledByUser]


def _client(exc):
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/boom")
    def boom():
        raise exc

    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k.__name__)
def test_each_status_through_one_route(kind):
    r = _client(kind("it broke")).get("/boom")
    assert r.status_code == kind.http_status
    assert {k: r.json()[k] for k in ("error", "detail", "code")} == {"error": "it broke", "detail": "it broke", "code": kind.__name__}


def test_job_cancelled_is_499():
    from app.server.core.jobs import JobCancelled
    r = _client(JobCancelled("stopped")).get("/boom")
    assert r.status_code == 499 and r.json()["code"] == "JobCancelled"


def test_per_class_status_not_inherited():
    from app.server.core.registration.mesh_import import UploadTooLarge
    r = _client(UploadTooLarge("big")).get("/boom")
    assert r.status_code == 413 and r.json()["code"] == "UploadTooLarge"
