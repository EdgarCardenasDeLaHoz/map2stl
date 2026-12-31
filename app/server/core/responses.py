"""
core/responses.py — Centralized HTTP response builders.

Eliminates duplicated JSONResponse(content={"error": ...}, status_code=...)
patterns across all routers (~50+ call sites).
"""

from __future__ import annotations

from fastapi.responses import JSONResponse

from app.server.core.errors import PROBLEM_MEDIA_TYPE, problem


def error_response(msg: str, status: int = 500) -> JSONResponse:
    """An error response in the one shape (RFC 9457 problem details; ``instance`` is added by the middleware)."""
    return JSONResponse(content=problem(status, msg), status_code=status, media_type=PROBLEM_MEDIA_TYPE)
