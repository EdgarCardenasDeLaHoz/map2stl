"""
core/responses.py — Centralized HTTP response builders.

Eliminates duplicated JSONResponse(content={"error": ...}, status_code=...)
patterns across all routers (~50+ call sites).
"""

from __future__ import annotations

from fastapi import Response
from fastapi.responses import JSONResponse

from app.server.core.errors import PROBLEM_MEDIA_TYPE, problem


def error_response(msg: str, status: int = 500) -> JSONResponse:
    """An error response in the one shape (RFC 9457 problem details; ``instance`` is added by the middleware)."""
    return JSONResponse(content=problem(status, msg), status_code=status, media_type=PROBLEM_MEDIA_TYPE)


def job_location(task_id: str) -> str:
    """Where a started job is read, cancelled and streamed: the one job API."""
    return f"/api/jobs/{task_id}"


def accepted(body: dict) -> JSONResponse:
    """``202 Accepted`` with ``Location: /api/jobs/{task_id}``, for a job start that builds its own response."""
    return JSONResponse(content=body, status_code=202, headers={"Location": job_location(body["task_id"])})


def locate(response: Response, task_id: str) -> None:
    """Add ``Location`` to a job start that returns a dict (the route declares ``status_code=202``)."""
    response.headers["Location"] = job_location(task_id)
