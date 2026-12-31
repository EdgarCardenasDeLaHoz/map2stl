"""F-APICONTRACT step 10: every error answers RFC 9457 problem details (application/problem+json)."""

from __future__ import annotations

import pytest

from app.api_models import errors as em
from app.server.core.errors import KIND_TITLES, problem
from geo2stl.errors import (
    CancelledByUser,
    GoneError,
    InputError,
    NotFoundError,
    TooLargeError,
    UnavailableError,
    UpstreamError,
)

CT = "application/problem+json"


def _check(r, status, code, type_, title, detail, instance):
    assert r.status_code == status and r.headers["content-type"].split(";")[0] == CT, r.text
    body = r.json()
    assert body["type"] == type_ and body["title"] == title and body["status"] == status
    assert body["detail"] == detail and body["error"] == detail      # error: transitional copy
    assert body["instance"] == instance and body["code"] == code
    em.Problem.model_validate(body)
    return body


@pytest.mark.parametrize("exc, status, code, title", [
    (InputError, 400, "InputError", "Invalid input"),
    (NotFoundError, 404, "NotFoundError", "Not found"),
    (GoneError, 410, "GoneError", "No longer available"),
    (TooLargeError, 413, "TooLargeError", "Too large"),
    (UpstreamError, 502, "UpstreamError", "Upstream service failed"),
    (UnavailableError, 503, "UnavailableError", "Temporarily unavailable"),
    (CancelledByUser, 499, "CancelledByUser", "Cancelled"),
])
def test_domain_error_kinds(client, monkeypatch, exc, status, code, title):
    from app.server.routers import geocode as geo

    def boom(*a, **k):
        raise exc("it went wrong")

    monkeypatch.setattr(geo._geocode, "search_places", boom)
    r = client.get("/api/geocode", params={"q": "x"})
    _check(r, status, code, f"/problems/{code[0].lower()}{''.join('-' + c.lower() if c.isupper() else c for c in code[1:])}",
           title, "it went wrong", "/api/geocode")


def test_subclass_takes_the_title_of_its_kind_and_its_own_type(client, monkeypatch):
    from app.server.routers import geocode as geo

    class DemGoneLike(GoneError):
        pass

    monkeypatch.setattr(geo._geocode, "search_places", lambda *a: (_ for _ in ()).throw(DemGoneLike("dem 3 expired")))
    _check(client.get("/api/geocode", params={"q": "x"}), 410, "DemGoneLike", "/problems/dem-gone-like",
           KIND_TITLES["GoneError"], "dem 3 expired", "/api/geocode")


def test_http_exception_and_unknown_route(client):
    r = client.get("/api/benchmark/regions/nowhere")
    _check(r, 404, "HttpError", "about:blank", "Not Found", "Unknown benchmark region",
           "/api/benchmark/regions/nowhere")
    missing = client.get("/api/no-such-route")
    assert missing.status_code == 404 and missing.headers["content-type"].startswith(CT)


def test_error_response_and_plain_json_error_are_converted(client):
    # error_response (core/responses.py) and a router's own JSONResponse({"error": ...}) both end as problems.
    r = client.post("/api/benchmark/score", json={"region": "nowhere"})      # HTTPException
    assert r.status_code == 404 and r.headers["content-type"].startswith(CT)
    r = client.get("/api/geocode/edge-landmarks", params={"north": 1, "south": 2, "east": 2, "west": 1})
    assert r.status_code == 400 and r.headers["content-type"].startswith(CT)
    body = r.json()
    assert body["instance"] == "/api/geocode/edge-landmarks" and body["detail"] == body["error"]
    assert body["status"] == 400 and body["type"] == "about:blank"


def test_validation_error_shape(client):
    r = client.post("/api/benchmark/score", json={"heights_from": 3})
    body = _check_validation(r)
    assert body["errors"][0]["loc"][-1] in ("region", "heights_from")
    em.ValidationProblem.model_validate(body)


def _check_validation(r):
    assert r.status_code == 422 and r.headers["content-type"].split(";")[0] == CT
    body = r.json()
    assert body["type"] == "/problems/validation-error" and body["title"] == "Request validation failed"
    assert body["status"] == 422 and body["code"] == "ValidationError"
    assert body["instance"] == "/api/benchmark/score" and body["detail"] and body["error"] == body["detail"]
    assert {"loc", "msg", "type"} <= set(body["errors"][0])
    return body


def test_successful_and_non_json_responses_are_untouched(client):
    r = client.get("/api/benchmark/usage")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")


def test_problem_builder():
    body = problem(502, "x", code="UpstreamError", domain=True)
    assert body["type"] == "/problems/upstream-error" and "instance" not in body


def test_schema_labels_error_bodies_problem_json(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path, method, status, schema in [
        ("/api/benchmark/regions/{region}", "get", "404", "Problem"),
        ("/api/benchmark/score", "post", "422", "ValidationProblem"),
        ("/api/plate/plates/{slug}", "get", "404", "Problem"),
        ("/api/skyline/runs", "post", "409", "Problem"),
    ]:
        content = paths[path][method]["responses"][status]["content"]
        assert list(content) == [CT] and content[CT]["schema"]["$ref"].endswith(f"/{schema}")
