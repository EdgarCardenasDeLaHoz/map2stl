"""The one error body: RFC 9457 problem details, ``Content-Type: application/problem+json``.

``type`` is a stable identifier (``/problems/<code-kebab>``, never dereferenced; ``about:blank`` for a
plain HTTP error with no domain class), ``title`` the fixed summary of that type, ``status`` the HTTP
status, ``detail`` this occurrence's message, ``instance`` the request path and ``code`` the domain
class name. ``error`` repeats ``detail`` for one release so clients that read it keep working;
read ``detail`` first. ``app/server/core/errors.py`` builds the body.
"""

from __future__ import annotations

from pydantic import Field

from app.api_models.base import ApiModel


class Problem(ApiModel):
    type: str = Field(description="Stable problem identifier, `/problems/<code-kebab>` or `about:blank`.")
    title: str
    status: int
    detail: str
    instance: str | None = Field(None, description="The request path.")
    code: str = Field(description="The domain error class name.")
    error: str | None = Field(None, description="Deprecated: the same text as `detail`.")


class FieldProblem(ApiModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationProblem(Problem):
    """A 422: the request did not fit its model; ``errors`` lists each field."""

    errors: list[FieldProblem]


__all__ = ["FieldProblem", "Problem", "ValidationProblem"]
