"""The error body routes return with a 4xx or 5xx status.

Today ``{"error": message}`` (``core/responses.py::error_response`` and the region routes);
F-APICONTRACT step 10 adds ``code`` and ``detail`` here.
"""

from __future__ import annotations

from app.api_models.base import ApiModel


class ApiError(ApiModel):
    error: str
