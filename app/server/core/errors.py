"""core/errors.py - map the domain-error hierarchy to HTTP (F-ERRORS step 4).

Every ``geo2stl.errors.Map2stlError`` (``JobCancelled`` included, it is a ``CancelledByUser``)
answers with its class's ``http_status`` and the body
``{"error": msg, "detail": msg, "code": "<ClassName>"}``. ``detail`` repeats ``error`` for one
release so clients that read it keep working; F-APICONTRACT step 10 owns the documented shape.
"""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from geo2stl.errors import Map2stlError


async def map2stl_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    # Starlette types handlers as taking any Exception; it only calls this one for Map2stlError.
    assert isinstance(exc, Map2stlError)
    msg = str(exc)
    return JSONResponse(status_code=exc.http_status,
                        content={"error": msg, "detail": msg, "code": type(exc).__name__})


def install_error_handlers(app: FastAPI) -> None:
    """Register the one handler for every ``Map2stlError``."""
    app.add_exception_handler(Map2stlError, map2stl_error_handler)
