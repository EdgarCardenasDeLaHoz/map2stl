"""core/errors.py - every error answers RFC 9457 problem details (F-ERRORS step 4, F-APICONTRACT step 10).

``application/problem+json`` with ``{type, title, status, detail, instance, code}`` (and ``errors`` on a
422). ``error`` repeats ``detail`` for one release. Three handlers build it (``Map2stlError``,
``HTTPException``, request validation); ``error_response`` and the routers' plain
``JSONResponse({"error": ...}, status)`` returns are converted by :class:`ProblemDetailsMiddleware`,
which also fills ``instance``. The body is described by ``app/api_models/errors.py``.
"""
from __future__ import annotations

import http
import json
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from geo2stl.errors import Map2stlError

PROBLEM_MEDIA_TYPE = "application/problem+json"

#: Fixed summary per domain kind; a subclass (``DemGone``) takes the title of its nearest listed base.
KIND_TITLES = {
    "InputError": "Invalid input",
    "NotFoundError": "Not found",
    "GoneError": "No longer available",
    "TooLargeError": "Too large",
    "UpstreamError": "Upstream service failed",
    "UnavailableError": "Temporarily unavailable",
    "CancelledByUser": "Cancelled",
    "Map2stlError": "Server error",
}
VALIDATION_CODE = "ValidationError"
HTTP_CODE = "HttpError"


def _kebab(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower().lstrip("_")


def _phrase(status: int) -> str:
    try:
        return http.HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def problem(status: int, detail: str, *, code: str | None = None, title: str | None = None,
            instance: str | None = None, domain: bool = False, **extra) -> dict:
    """The problem body. ``domain`` marks a ``code`` that names a domain class (gets a ``/problems/`` type)."""
    code = code or HTTP_CODE
    body = {
        "type": f"/problems/{_kebab(code)}" if domain else "about:blank",
        "title": title or _phrase(status),
        "status": status,
        "detail": detail,
        "instance": instance,
        "code": code,
        "error": detail,
    }
    body.update(extra)
    if instance is None:
        del body["instance"]
    return body


def _response(status: int, body: dict, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


def domain_problem(exc: Map2stlError, instance: str | None = None) -> dict:
    title = next((KIND_TITLES[c.__name__] for c in type(exc).__mro__ if c.__name__ in KIND_TITLES),
                 KIND_TITLES["Map2stlError"])
    return problem(exc.http_status, str(exc), code=type(exc).__name__, title=title,
                   instance=instance, domain=True)


async def map2stl_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Starlette types handlers as taking any Exception; it only calls this one for Map2stlError.
    assert isinstance(exc, Map2stlError)
    return _response(exc.http_status, domain_problem(exc, request.url.path))


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    detail = exc.detail if isinstance(exc.detail, str) else json.dumps(exc.detail, default=str)
    return _response(exc.status_code, problem(exc.status_code, detail, instance=request.url.path),
                     getattr(exc, "headers", None))


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
    first = errors[0] if errors else None
    detail = (f"{'.'.join(map(str, first['loc']))}: {first['msg']}"
              + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else "")) if first else "Invalid request"
    return _response(422, problem(422, detail, code=VALIDATION_CODE, title="Request validation failed",
                                  instance=request.url.path, domain=True, errors=errors))


def to_problem(status: int, data: object, path: str) -> dict | None:
    """A legacy error body (``{"error": ...}`` or ``{"detail": "..."}``) as problem details, or ``None``
    when ``data`` is already a problem with its ``instance``, or no message can be found."""
    if not isinstance(data, dict):
        return None
    if "type" in data and "status" in data:
        return None if data.get("instance") else {**data, "instance": path}
    msg = data.get("error") if isinstance(data.get("error"), str) else data.get("detail")
    if not isinstance(msg, str):
        return None
    extra = {k: v for k, v in data.items() if k not in ("error", "detail")}
    return problem(status, msg, instance=path, **extra)


class ProblemDetailsMiddleware:
    """Rewrite a JSON error response (status >= 400) that is not yet problem details.

    Error bodies are small, so they are buffered; every other response streams through untouched.
    Add it inside ``GZipMiddleware`` (before it), so it sees the body uncompressed.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        held: dict | None = None
        chunks: list[bytes] = []

        async def flush_plain():
            nonlocal held
            await send(held)
            for c in chunks:
                await send({"type": "http.response.body", "body": c, "more_body": True})
            held = None
            chunks.clear()

        async def wrapper(message):
            nonlocal held
            if message["type"] == "http.response.start":
                ctype = next((v.decode("latin-1") for k, v in message["headers"] if k.lower() == b"content-type"), "")
                if message["status"] >= 400 and ctype.split(";")[0].strip() in ("application/json", PROBLEM_MEDIA_TYPE):
                    held = message
                    return
                await send(message)
                return
            if held is None:
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = b"".join(chunks)
            try:
                new = to_problem(held["status"], json.loads(body), scope["path"])
            except ValueError:
                new = None
            if new is None:
                await send(held)
                await send({"type": "http.response.body", "body": body})
                held = None
                return
            out = json.dumps(new, ensure_ascii=False, allow_nan=False).encode()
            headers = [(k, v) for k, v in held["headers"] if k.lower() not in (b"content-type", b"content-length")]
            headers += [(b"content-type", PROBLEM_MEDIA_TYPE.encode()), (b"content-length", str(len(out)).encode())]
            await send({**held, "headers": headers})
            await send({"type": "http.response.body", "body": out})
            held = None

        await self.app(scope, receive, wrapper)
        if held is not None:      # the app ended without a final body message
            await flush_plain()


def problem_media_types(schema: dict) -> dict:
    """In an OpenAPI schema, label the 4xx/5xx bodies that are ``Problem`` models ``application/problem+json``."""
    for path in schema.get("paths", {}).values():
        for op in path.values():
            if not isinstance(op, dict):
                continue
            for status, resp in op.get("responses", {}).items():
                content = resp.get("content") if isinstance(resp, dict) else None
                if status[:1] in "45" and content and "application/json" in content:
                    ref = json.dumps(content["application/json"])
                    if "/Problem" in ref or "/ValidationProblem" in ref:
                        content[PROBLEM_MEDIA_TYPE] = content.pop("application/json")
    return schema


def install_error_handlers(app: FastAPI) -> None:
    """Register the handlers and label the schema; add :class:`ProblemDetailsMiddleware` separately."""
    app.add_exception_handler(Map2stlError, map2stl_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    original = app.openapi

    def openapi() -> dict:
        first = app.openapi_schema is None
        schema = original()
        if first:
            problem_media_types(schema)
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
